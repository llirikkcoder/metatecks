from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from pytils.translit import slugify

from apps.catalog.models import Brand, Product
from apps.third_party.cml.brands import get_imported_brand
from apps.third_party.cml.models import ImportedBrand, ImportedProduct


class Command(BaseCommand):
    help = 'Проверить или восстановить один бренд из 1С. Без --apply данные не меняются.'

    def add_arguments(self, parser):
        parser.add_argument('--name', required=True)
        parser.add_argument('--create-site-brand', action='store_true')
        parser.add_argument('--apply', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        name = options['name'].strip()
        if not name or len(name) > 127:
            raise CommandError('Нужно непустое имя бренда длиной до 127 символов.')
        incoming = ImportedProduct.objects.filter(brand_name__iexact=name)
        if not incoming.exists():
            raise CommandError('Нет входящих товаров с таким именем бренда.')
        imported = ImportedBrand.objects.filter(name__iexact=name).first()
        site = imported.brand_obj if imported and imported.brand_obj_id else (
            Brand.objects.filter(name__iexact=name).first()
        )
        products = Product.objects.filter(
            pk__in=incoming.values('product_obj_id'), brand__isnull=True, keep_brand=False,
        )
        self.stdout.write(f'{name}: входящих товаров {incoming.count()}, без бренда на сайте {products.count()}')
        if not options['apply']:
            self.stdout.write('Проверка без изменений. Для применения добавьте --apply.')
            return
        if not site and not options['create_site_brand']:
            raise CommandError('Нет бренда сайта. Для его создания укажите --create-site-brand.')
        if not site:
            base = slugify(name)[:245] or 'brand'
            slug = base
            suffix = 1
            while Brand.objects.filter(slug=slug).exists():
                slug = f'{base}-{suffix}'
                suffix += 1
            site = Brand.objects.create(name=name, slug=slug)
        imported = imported or get_imported_brand(name)
        imported.brand_obj = site
        imported.save(update_fields=['brand_obj'])
        linked = incoming.filter(brand__isnull=True).update(brand=imported)
        updated = 0
        for product in products.iterator(chunk_size=200):
            product.brand = site
            product.brand_name = imported.name_clean
            product.save(update_fields=['brand', 'brand_name'])
            updated += 1
        self.stdout.write(f'Бренд сайта #{site.pk}; привязано к справочнику {linked}, обновлено товаров {updated}.')
