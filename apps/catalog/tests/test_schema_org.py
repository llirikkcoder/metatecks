import json
import re
from types import SimpleNamespace

from django.test import RequestFactory, TestCase

from apps.catalog.templatetags.catalog_extras import (
    schema_org_breadcrumbs,
    schema_org_product,
    schema_org_site,
)


def _extract_json_ld(html):
    return [
        json.loads(block)
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    ]


class SchemaOrgTests(TestCase):

    def setUp(self):
        self.factory = RequestFactory()
        self.request = self.factory.get('/catalog/cat/subcat/item/', HTTP_HOST='metateks.ru', secure=True)

    def test_site_schema_contains_org_and_website(self):
        header = SimpleNamespace(contacts_phone='+7 495 748-99-98', contacts_email='info@metateks.ru')
        blocks = _extract_json_ld(schema_org_site(self.request, header))
        self.assertEqual([b['@type'] for b in blocks], ['Organization', 'WebSite'])
        self.assertEqual(blocks[0]['telephone'], '+7 495 748-99-98')
        self.assertEqual(blocks[0]['email'], 'info@metateks.ru')

    def test_breadcrumbs_and_product_schema(self):
        cat = SimpleNamespace(get_title=lambda: 'Погрузчики', get_absolute_url=lambda: '/catalog/loaders/')
        subcat = SimpleNamespace(
            get_title=lambda: 'Ковши',
            get_absolute_url=lambda: '/catalog/loaders/buckets/',
            get_photo=lambda: None,
        )
        product = SimpleNamespace(
            name='Ковш 1500 (Takeuchi TB125)',
            vendor_code='K-1500',
            price=45000,
            is_in_stock=True,
            brand=SimpleNamespace(name='Takeuchi'),
            get_absolute_url=lambda: '/catalog/loaders/buckets/k-1500/',
            get_meta_desc=lambda: 'Описание ковша',
            get_photo=lambda: SimpleNamespace(url='/media/k-1500.jpg'),
        )
        crumbs = _extract_json_ld(schema_org_breadcrumbs(self.request, cat, subcat, product))
        self.assertEqual(crumbs[0]['@type'], 'BreadcrumbList')
        self.assertEqual(len(crumbs[0]['itemListElement']), 5)

        prod = _extract_json_ld(schema_org_product(self.request, product, subcat))
        self.assertEqual(prod[0]['@type'], 'Product')
        self.assertEqual(prod[0]['sku'], 'K-1500')
        self.assertEqual(prod[0]['brand']['name'], 'Takeuchi')
        self.assertEqual(prod[0]['offers']['price'], '45000')
        self.assertEqual(prod[0]['offers']['availability'], 'https://schema.org/InStock')
