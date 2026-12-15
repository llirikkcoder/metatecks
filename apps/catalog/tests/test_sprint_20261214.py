from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from apps.catalog.models import (
    Attribute,
    Brand,
    Category,
    Product,
    ProductDocument,
    ProductModel,
    SubCategory,
)


class Sprint20261214Tests(TestCase):

    def setUp(self):
        self.cat = Category.objects.create(name='Мини-экскаваторы', slug='mini-excavators', is_shown=True, order=1)
        self.attr1 = Attribute.objects.create(
            name='Посадка', name_filter='Посадка', slug='posadka', attr_type='string', is_synced_with_1c=True, order=1
        )
        self.attr2 = Attribute.objects.create(
            name='Ширина', name_filter='Ширина', slug='shirina', attr_type='int', is_synced_with_1c=True, order=2
        )
        self.subcat = SubCategory.objects.create(
            category=self.cat,
            name='Ковши',
            slug='buckets',
            is_shown=True,
            attribute_in_filter=self.attr1,
            second_attribute_in_filter=self.attr2,
            order=1,
        )
        self.model1 = ProductModel.objects.create(
            category=self.cat,
            sub_category=self.subcat,
            name='Модель 1',
            price=10000,
            is_shown=True,
            attrs={f'a{self.attr1.id}': 'MS01', f'a{self.attr2.id}': 300},
            order=1,
        )
        self.model2 = ProductModel.objects.create(
            category=self.cat,
            sub_category=self.subcat,
            name='Модель 2',
            price=12000,
            is_shown=True,
            attrs={f'a{self.attr1.id}': 'MS01', f'a{self.attr2.id}': 500},
            order=2,
        )
        self.other_brand = Brand.objects.create(name='Прочее', slug='prochee', order=99)
        self.p1 = Product.objects.create(
            category=self.cat,
            sub_category=self.subcat,
            model=self.model1,
            brand=self.other_brand,
            name='Ковш 300 (Takeuchi TB125)',
            slug='kovsh-300-takeuchi-tb125',
            is_shown=True,
        )
        self.p2 = Product.objects.create(
            category=self.cat,
            sub_category=self.subcat,
            model=self.model2,
            brand=self.other_brand,
            name='Ковш 500 (Yanmar VIO35)',
            slug='kovsh-500-yanmar-vio35',
            is_shown=True,
        )

    def test_product_order_auto_increments(self):
        self.assertGreater(self.p2.order, self.p1.order)

    def test_product_documents_shown_on_product_page(self):
        ProductDocument.objects.create(
            model=self.model1,
            title='Паспорт изделия',
            file=SimpleUploadedFile('passport.pdf', b'%PDF-1.4 test'),
            is_shown=True,
            order=2,
        )
        ProductDocument.objects.create(
            model=self.model1,
            title='Инструкция',
            file=SimpleUploadedFile('manual.pdf', b'%PDF-1.4 test'),
            is_shown=True,
            order=1,
        )
        ProductDocument.objects.create(
            model=self.model1,
            title='Скрытый файл',
            file=SimpleUploadedFile('hidden.pdf', b'%PDF-1.4 test'),
            is_shown=False,
            order=3,
        )
        docs = list(self.model1.get_documents().values_list('title', flat=True))
        self.assertEqual(docs, ['Инструкция', 'Паспорт изделия'])

        resp = Client().get(self.p1.get_absolute_url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Инструкция')
        self.assertContains(resp, 'Паспорт изделия')
        self.assertNotContains(resp, 'Скрытый файл')

    def test_second_attribute_in_filter_renders_and_filters(self):
        url = self.subcat.get_absolute_url()
        resp = Client().get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-attr="posadka"')
        self.assertContains(resp, 'data-attr="shirina"')

        filtered = Client().get(f'{url}?posadka=MS01&shirina=500')
        self.assertEqual(filtered.status_code, 200)
        products = list(filtered.context['products'])
        self.assertEqual(products, [self.p2])

    def test_prochee_brand_expands_and_filters_models(self):
        url = self.subcat.get_absolute_url()
        resp = Client().get(url)
        self.assertEqual(resp.status_code, 200)
        brand_options = resp.context['brand_options']
        prochee = next(o for o in brand_options if o['name'] == 'Прочее')
        self.assertEqual(prochee['models'], ['Takeuchi TB125', 'Yanmar VIO35'])

        filtered = Client().get(f'{url}?mm=Прочее|Takeuchi TB125')
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(list(filtered.context['products']), [self.p1])

    def test_admin_subcategory_changelist_and_change_pages_return_200(self):
        User = get_user_model()
        admin = User.objects.create_superuser(email='admin@metateks.ru', password='pass')
        client = Client()
        client.force_login(admin)

        self.assertEqual(client.get('/admin/catalog/subcategory/').status_code, 200)
        self.assertEqual(client.get(f'/admin/catalog/subcategory/{self.subcat.pk}/change/').status_code, 200)
        self.assertEqual(client.get(f'/admin/catalog/productmodel/{self.model1.pk}/change/').status_code, 200)
        self.assertEqual(client.get('/admin/catalog/product/').status_code, 200)
