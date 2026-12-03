"""Регистрация входящих брендов без автоматического назначения случайных имён сайту."""

from .models import ImportedBrand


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
