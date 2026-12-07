from decimal import Decimal
from importlib import import_module
from io import StringIO
from types import SimpleNamespace
from uuid import uuid4

from django.contrib import admin
from django.apps import apps
from django.db import connection
from django.core.management import call_command
from django.forms import modelform_factory
from django.http import Http404
from django.test import RequestFactory, TestCase

from apps.addresses.models import City, Warehouse
from apps.catalog.admin.products import ProductAdmin
from apps.catalog.admin_forms import ProductForm
from apps.catalog.models import Brand, Category, Product, ProductModel, SubCategory
from apps.catalog.views.product import ProductView
from apps.catalog.views.categories import SubCategoryView
from apps.third_party.cml.brands import get_imported_brand
from apps.third_party.cml.models import (
    ImportedBrand, ImportedGroup, ImportedProduct, ImportedStockBalance, ImportedWarehouse,
)
from apps.third_party.cml.pipelines import ProductPipeline
from apps.third_party.cml.sync import sync_products, sync_stock_balance, sync_products_in_stock


class CmlAssignmentsTest(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Source', slug='test-source')
        self.destination = Category.objects.create(name='Destination', slug='test-destination')
        self.source = SubCategory.objects.create(name='Source', slug='test-source', category=self.category)
        self.target = SubCategory.objects.create(name='Target', slug='test-target', category=self.destination)
        self.group = ImportedGroup.objects.create(
            id=str(uuid4()), name='Test group', subcategory_obj=self.source, do_not_sync=False,
        )
        self.original_brand = Brand.objects.create(name='SourceBrand', slug='test-source-brand')
        self.custom_brand = Brand.objects.create(name='SiteBrand', slug='test-site-brand')
        self.imported_brand = ImportedBrand.objects.create(
            name='SourceBrand', name_clean='SourceBrand', brand_obj=self.original_brand,
        )
        self.incoming = ImportedProduct.objects.create(
            id=str(uuid4()), model_id=str(uuid4()), product_id=str(uuid4()),
            name='Test bucket (SourceBrand)', group=self.group, price=100,
            brand=self.imported_brand, brand_name='SourceBrand',
        )
        sync_products()
        self.incoming.refresh_from_db()
        self.product = self.incoming.product_obj

    def repeat_exchange(self, price=225):
        self.incoming.price = price
        self.incoming.save()
        sync_products()
        sync_products()
        self.product.refresh_from_db()
        self.incoming.refresh_from_db()

    def test_manual_brand_survives_repeated_exchange_and_can_return_to_1c(self):
        self.product.brand = self.custom_brand
        self.product.keep_brand = True
        self.product.save()
        self.repeat_exchange()
        self.assertEqual(self.product.brand, self.custom_brand)
        self.assertEqual(self.product.brand_name, 'SiteBrand')
        self.assertEqual(self.product.price, Decimal('225'))
        self.imported_brand.refresh_from_db()
        self.assertEqual(self.imported_brand.name_clean, 'SourceBrand')
        self.product.keep_brand = False
        self.product.save()
        self.repeat_exchange()
        self.assertEqual(self.product.brand, self.original_brand)
        self.assertEqual(self.product.brand_name, 'SourceBrand')

    def test_manual_empty_brand_is_preserved(self):
        self.product.brand = None
        self.product.keep_brand = True
        self.product.save()
        self.repeat_exchange()
        self.assertIsNone(self.product.brand)

    def test_individual_import_mapping_takes_priority_over_shared_brand(self):
        self.incoming.brand_obj = self.custom_brand
        self.incoming.save()
        self.repeat_exchange()
        self.assertEqual(self.product.brand, self.custom_brand)
        self.assertEqual(self.product.brand_name, 'SiteBrand')

    def test_transfer_keeps_identity_price_stock_and_other_products(self):
        original_id = self.product.pk
        original_model = self.product.model_id
        original_1c_id = self.product.id_1c
        sibling = Product.objects.create(
            name='Sibling', slug='test-sibling', model=self.product.model,
        )
        self.product.sub_category = self.target
        self.product.keep_sub_category = True
        self.product.save()
        city = City.objects.create(name='Test city', subdomain='test-city')
        warehouse = Warehouse.objects.create(name='Test warehouse', city=city)
        imported_warehouse = ImportedWarehouse.objects.create(
            id=str(uuid4()), name='Warehouse', warehouse_obj=warehouse,
        )
        ImportedStockBalance.objects.create(
            warehouse_id=imported_warehouse.pk, product_id=self.incoming.pk, number=7,
        )
        self.repeat_exchange()
        sync_stock_balance()
        sync_products_in_stock()
        self.product.refresh_from_db()
        sibling.refresh_from_db()
        self.assertEqual((self.product.pk, self.product.model_id, self.product.id_1c),
                         (original_id, original_model, original_1c_id))
        self.assertEqual(self.incoming.product_obj_id, original_id)
        self.assertEqual(self.product.sub_category, self.target)
        self.assertEqual(self.product.category, self.destination)
        self.assertEqual(self.product.price, Decimal('225'))
        self.assertEqual(self.product.stock_balance.get(warehouse=warehouse).number, 7)
        self.assertEqual(self.product.number_in_stock, 7)
        self.assertEqual(sibling.sub_category, self.source)
        self.assertIn(self.product, self.target.shown_products)
        self.assertNotIn(self.product, self.source.shown_products)
        self.assertIn(self.product.model, self.target.shown_models)

    def test_turning_off_manual_category_restores_source(self):
        self.product.keep_sub_category = True
        self.product.sub_category = self.target
        self.product.save()
        self.product.keep_sub_category = False
        self.product.save()
        self.product.refresh_from_db()
        self.assertEqual(self.product.sub_category, self.source)
        self.assertEqual(self.product.category, self.category)

    def test_partial_stock_save_keeps_manual_assignments(self):
        self.product.keep_brand = self.product.keep_sub_category = True
        self.product.brand = self.custom_brand
        self.product.sub_category = self.target
        self.product.save()
        self.product.number_in_stock = 3
        self.product.save(update_fields=['number_in_stock'])
        self.product.refresh_from_db()
        self.assertEqual(self.product.sub_category, self.target)
        self.assertEqual(self.product.brand, self.custom_brand)
        self.assertTrue(self.product.is_in_stock)

    def test_exchange_repairs_wrong_model_without_duplicating_product(self):
        other = ProductModel.objects.create(name='Other', sub_category=self.target, price=999)
        self.product.model = other
        self.product.save()
        self.repeat_exchange()
        self.assertEqual(self.product.model_id, self.incoming.model_obj_id)
        self.assertEqual(Product.objects.filter(id_1c=self.product.id_1c).count(), 1)
        self.assertEqual(self.product.price, Decimal('225'))

    def test_migration_preserves_legacy_transfer_and_custom_brand(self):
        other = ProductModel.objects.create(name='Legacy moved model', sub_category=self.target, price=999)
        self.product.model = other
        self.product.brand = self.custom_brand
        self.product.save()
        migration = import_module('apps.catalog.migrations.0032_product_manual_assignments')
        migration.preserve_existing_assignments(apps, SimpleNamespace(connection=connection))
        self.repeat_exchange()
        self.assertTrue(self.product.keep_sub_category)
        self.assertTrue(self.product.keep_brand)
        self.assertEqual(self.product.sub_category, self.target)
        self.assertEqual(self.product.brand, self.custom_brand)
        self.assertEqual(self.product.model_id, self.incoming.model_obj_id)
        self.assertEqual(self.product.price, Decimal('225'))

    def test_admin_changes_automatically_mark_manual_fields(self):
        form_class = modelform_factory(Product, form=ProductForm, fields=(
            'brand', 'keep_brand', 'sub_category', 'keep_sub_category', 'gallery', 'gallery_3d',
        ))
        form = form_class(data={'brand': self.custom_brand.pk, 'sub_category': self.target.pk},
                          instance=self.product)
        self.assertTrue(form.is_valid(), form.errors)
        product = form.save()
        self.assertTrue(product.keep_brand)
        self.assertTrue(product.keep_sub_category)
        self.repeat_exchange()
        self.assertEqual(self.product.sub_category, self.target)
        self.assertEqual(self.product.brand, self.custom_brand)
        # Снятие флажков без изменения полей действительно возвращает режим 1С.
        form = form_class(data={'brand': self.custom_brand.pk, 'sub_category': self.target.pk},
                          instance=self.product)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.repeat_exchange()
        self.assertFalse(self.product.keep_brand)
        self.assertFalse(self.product.keep_sub_category)
        self.assertEqual(self.product.brand, self.original_brand)
        self.assertEqual(self.product.sub_category, self.source)

    def test_admin_prevents_changing_1c_model_to_move_product(self):
        model_admin = ProductAdmin(Product, admin.site)
        self.assertIn('model', model_admin.get_readonly_fields(RequestFactory().get('/'), self.product))

    def test_old_product_url_redirects_to_transferred_product_preserving_query(self):
        old_url = self.product.get_absolute_url()
        self.product.sub_category = self.target
        self.product.keep_sub_category = True
        self.product.save()
        request = RequestFactory().get(old_url, {'utm_source': 'ad'})
        response = ProductView.as_view()(request, product_id=self.product.pk)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], self.product.get_absolute_url() + '?utm_source=ad')
        self.product.is_shown = False
        self.product.save()
        with self.assertRaises(Http404):
            ProductView.as_view()(request, product_id=self.product.pk)

    def test_unknown_brand_is_registered_without_publishing_unreviewed_site_brand(self):
        self.incoming.brand = None
        self.incoming.brand_name = 'NewBrand'
        self.incoming.save()
        self.repeat_exchange()
        self.assertEqual(self.incoming.brand.name, 'NewBrand')
        self.assertFalse(Brand.objects.filter(name='NewBrand').exists())
        self.assertIsNone(self.product.brand)
        self.assertEqual(get_imported_brand('newbrand').pk, self.incoming.brand_id)
        self.assertIsNone(get_imported_brand('  '))

    def test_pipeline_registers_new_brand_and_preserves_curated_mapping(self):
        item = SimpleNamespace(
            id=str(uuid4()), name='Bucket (PipelineBrand)', group_ids=[self.group.pk],
            additional_fields=[], bar_code='', vendor_code='', description='',
            properties={}, image_path='',
        )
        ProductPipeline().process_item(item)
        imported = ImportedProduct.objects.get(pk=item.id)
        self.assertEqual(imported.brand.name, 'PipelineBrand')
        imported.brand.name_clean = 'Reviewed name'
        imported.brand.brand_obj = self.custom_brand
        imported.brand.save()
        ProductPipeline().process_item(item)
        imported.refresh_from_db()
        self.assertEqual(imported.brand.name_clean, 'Reviewed name')
        self.assertEqual(imported.brand.brand_obj, self.custom_brand)

    def test_reconciliation_is_dry_run_by_default_and_idempotent(self):
        self.incoming.brand = None
        self.incoming.brand_name = 'Волгодонец'
        self.incoming.save()
        self.product.brand = None
        self.product.save()
        call_command('reconcile_cml_brand', name='Волгодонец', create_site_brand=True, stdout=StringIO())
        self.assertFalse(Brand.objects.filter(name='Волгодонец').exists())
        self.assertFalse(ImportedBrand.objects.filter(name='Волгодонец').exists())
        for _ in range(2):
            call_command('reconcile_cml_brand', name='Волгодонец', create_site_brand=True,
                         apply=True, stdout=StringIO())
        self.product.refresh_from_db()
        self.assertEqual(self.product.brand.name, 'Волгодонец')
        self.assertEqual(Brand.objects.filter(name='Волгодонец').count(), 1)
        self.repeat_exchange()
        self.assertEqual(self.product.brand.name, 'Волгодонец')

    def test_reconciliation_does_not_replace_manual_brand(self):
        self.incoming.brand_name = 'Волгодонец'
        self.incoming.brand = None
        self.incoming.save()
        self.product.brand = self.custom_brand
        self.product.keep_brand = True
        self.product.save()
        call_command('reconcile_cml_brand', name='Волгодонец', create_site_brand=True,
                     apply=True, stdout=StringIO())
        self.repeat_exchange()
        self.assertEqual(self.product.brand, self.custom_brand)

    def test_transferred_product_has_working_brand_filter_in_destination(self):
        self.product.keep_brand = self.product.keep_sub_category = True
        self.product.brand = self.custom_brand
        self.product.sub_category = self.target
        self.product.save()
        request = RequestFactory().get(self.target.get_absolute_url(), {'brand': self.custom_brand.pk})
        request.is_ajax = False
        response = SubCategoryView.as_view()(
            request, category=self.destination.slug, sub_category=self.target.slug,
        )
        self.assertIn(self.product, response.context_data['products'])
        options = response.context_data['brand_options']
        self.assertIn({'value': self.custom_brand.pk, 'name': 'SiteBrand', 'is_chosen': True, 'models': []}, options)

    def test_saving_imported_brand_in_admin_applies_existing_products(self):
        from django.contrib.admin.sites import AdminSite
        from apps.third_party.cml.admin import ImportedBrandAdmin
        self.incoming.brand_name = 'Avant/Multione/Митракс/Taian'
        self.incoming.brand = None
        self.incoming.save()
        self.product.brand = None
        self.product.keep_brand = False
        self.product.save()
        imported = ImportedBrand.objects.create(
            name='Avant/Multione/Митракс/Taian',
            name_clean='Avant/Multione/Митракс/Taian',
            do_not_sync=False,
            brand_obj=self.custom_brand,
        )
        admin_obj = ImportedBrandAdmin(ImportedBrand, AdminSite())
        request = RequestFactory().post('/admin/cml/importedbrand/')
        admin_obj.save_model(request, imported, form=None, change=True)
        self.incoming.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.incoming.brand, imported)
        self.assertEqual(self.product.brand, self.custom_brand)

    def test_reassigning_imported_brand_updates_existing_products_unless_keep_brand(self):
        from django.contrib.admin.sites import AdminSite
        from apps.third_party.cml.admin import ImportedBrandAdmin
        other_brand = Brand.objects.create(name='OtherBrand', slug='other-brand', order=20)
        self.incoming.brand_name = 'Takeuchi'
        self.incoming.save()
        self.product.brand = other_brand
        self.product.keep_brand = False
        self.product.save()
        imported = ImportedBrand.objects.create(
            name='Takeuchi',
            name_clean='Takeuchi',
            do_not_sync=False,
            brand_obj=self.custom_brand,
        )
        admin_obj = ImportedBrandAdmin(ImportedBrand, AdminSite())
        request = RequestFactory().post('/admin/cml/importedbrand/')
        admin_obj.save_model(request, imported, form=None, change=True)
        self.product.refresh_from_db()
        self.assertEqual(self.product.brand, self.custom_brand)

        # Если стоит keep_brand=True, повторная перепривязка его не трогает
        self.product.keep_brand = True
        self.product.save()
        imported.brand_obj = other_brand
        imported.save()
        admin_obj.save_model(request, imported, form=None, change=True)
        self.product.refresh_from_db()
        self.assertEqual(self.product.brand, self.custom_brand)
