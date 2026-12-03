from django.db import migrations, models


def preserve_existing_assignments(apps, schema_editor):
    ImportedProduct = apps.get_model('cml', 'ImportedProduct')
    Product = apps.get_model('catalog', 'Product')
    db = schema_editor.connection.alias
    moved = set()
    custom_brands = set()
    rows = ImportedProduct.objects.using(db).filter(product_obj__isnull=False).values_list(
        'product_obj_id', 'product_obj__model_id', 'model_obj_id',
        'product_obj__sub_category_id', 'model_obj__sub_category_id',
        'product_obj__brand_id', 'brand_obj_id', 'brand__brand_obj_id',
    )
    for product_id, site_model, source_model, site_subcat, source_subcat, site_brand, individual, shared in rows.iterator():
        if source_model and site_model != source_model and site_subcat != source_subcat:
            moved.add(product_id)
        if site_brand and site_brand != (individual or shared):
            custom_brands.add(product_id)
    Product.objects.using(db).filter(pk__in=moved).update(keep_sub_category=True)
    Product.objects.using(db).filter(pk__in=custom_brands).update(keep_brand=True)


class Migration(migrations.Migration):
    dependencies = [('catalog', '0031_alter_product_options'), ('cml', '0013_exchangeparsing')]

    operations = [
        migrations.AddField(
            model_name='product', name='keep_brand',
            field=models.BooleanField(
                'Бренд задан вручную', default=False,
                help_text='Не заменять выбранный бренд при обмене с 1С. Снимите флажок, чтобы вернуть бренд из 1С при следующем обмене.',
            ),
        ),
        migrations.AddField(
            model_name='product', name='keep_sub_category',
            field=models.BooleanField(
                'Подкатегория задана вручную', default=False,
                help_text='Размещать товар в выбранной подкатегории сайта, сохраняя модель, цену и остатки из 1С.',
            ),
        ),
        migrations.RunPython(preserve_existing_assignments, migrations.RunPython.noop),
    ]
