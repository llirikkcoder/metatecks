"""Регистрация входящих брендов без автоматического назначения случайных имён сайту."""

from apps.catalog.models import Product

from .models import ImportedBrand, ImportedProduct


def get_imported_brand(name):
    name = (name or '').strip()
    if not name or len(name) > 127:
        return None
    brand = ImportedBrand.objects.filter(name__iexact=name).first()
    if brand is None:
        brand = ImportedBrand.objects.create(
            name=name, name_clean=name, do_not_sync=True,
        )
    return brand


def apply_imported_brand(imported):
    """Привязать уже загруженные товары без бренда к назначенному бренду сайта."""
    if not imported or not imported.brand_obj_id or imported.do_not_sync:
        return 0, 0
    incoming = ImportedProduct.objects.filter(brand_name__iexact=imported.name)
    linked = incoming.filter(brand__isnull=True).update(brand=imported)
    products = Product.objects.filter(
        pk__in=incoming.values('product_obj_id'),
        brand__isnull=True,
        keep_brand=False,
    )
    updated = 0
    for product in products.iterator(chunk_size=200):
        product.brand = imported.brand_obj
        product.brand_name = imported.name_clean
        product.save(update_fields=['brand', 'brand_name'])
        updated += 1
    return linked, updated
