import json
from html.parser import HTMLParser
from django import template
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def to_json(value):
    """Convert value to JSON string for use in data attributes."""
    return mark_safe(json.dumps(value, ensure_ascii=False))


@register.filter
def with_photo(photos):
    """Фильтрует список фото, оставляя только те, у которых есть реальное изображение."""
    return [p for p in photos if p.photo_thumb_url]


_VOID_ELEMENTS = frozenset([
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
    'link', 'meta', 'param', 'source', 'track', 'wbr',
])


class _TagTracker(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag not in _VOID_ELEMENTS:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.stack:
            self.stack.remove(tag)


@register.filter
def fix_html(value):
    """Закрывает незакрытые HTML-теги в строке."""
    if not value:
        return value
    tracker = _TagTracker()
    tracker.feed(value)
    closing = ''.join(f'</{tag}>' for tag in reversed(tracker.stack))
    return mark_safe(value + closing)


@register.filter
def with_video(videos):
    """Фильтрует список видео, оставляя только те, у которых есть реальный контент."""
    return [v for v in videos if v.video and v.video.strip()]


def _abs_url(request, path):
    if not path:
        return ''
    if path.startswith('http://') or path.startswith('https://'):
        return path
    if request:
        return request.build_absolute_uri(path)
    return f'https://metateks.ru{path}'


def _render_json_ld(payload):
    raw = json.dumps(payload, ensure_ascii=False).replace('</', '<\\/')
    return mark_safe(f'<script type="application/ld+json">{raw}</script>')


@register.simple_tag
def schema_org_site(request, header=None):
    """JSON-LD Organization + WebSite для всех страниц."""
    base = _abs_url(request, '/')
    org = {
        '@context': 'https://schema.org',
        '@type': 'Organization',
        'name': 'Метатэкс',
        'url': base,
        'logo': _abs_url(request, '/static/images/og-image.jpeg'),
    }
    if header:
        if getattr(header, 'contacts_phone', None):
            org['telephone'] = header.contacts_phone
        if getattr(header, 'contacts_email', None):
            org['email'] = header.contacts_email
    website = {
        '@context': 'https://schema.org',
        '@type': 'WebSite',
        'name': 'Метатэкс',
        'url': base,
        'potentialAction': {
            '@type': 'SearchAction',
            'target': f'{base.rstrip("/")}/search/?q={{search_term_string}}',
            'query-input': 'required name=search_term_string',
        },
    }
    return mark_safe(f'{_render_json_ld(org)}\n{_render_json_ld(website)}')


@register.simple_tag
def schema_org_breadcrumbs(request, cat=None, subcat=None, product=None):
    """JSON-LD BreadcrumbList для категорий, подкатегорий и карточек товаров."""
    crumbs = [
        ('Главная', _abs_url(request, '/')),
        ('Каталог продукции', _abs_url(request, '/catalog/')),
    ]
    if cat:
        crumbs.append((cat.get_title(), _abs_url(request, cat.get_absolute_url())))
    if subcat:
        crumbs.append((subcat.get_title(), _abs_url(request, subcat.get_absolute_url())))
    if product:
        crumbs.append((product.name, _abs_url(request, product.get_absolute_url())))

    payload = {
        '@context': 'https://schema.org',
        '@type': 'BreadcrumbList',
        'itemListElement': [
            {
                '@type': 'ListItem',
                'position': idx,
                'name': name,
                'item': url,
            }
            for idx, (name, url) in enumerate(crumbs, start=1)
        ],
    }
    return _render_json_ld(payload)


@register.simple_tag
def schema_org_product(request, product, subcat=None):
    """JSON-LD Product + Offer для карточки товара."""
    url = _abs_url(request, product.get_absolute_url())
    data = {
        '@context': 'https://schema.org',
        '@type': 'Product',
        'name': product.name,
        'url': url,
    }
    desc = product.get_meta_desc() if hasattr(product, 'get_meta_desc') else ''
    if desc:
        data['description'] = desc
    vendor_code = getattr(product, 'vendor_code', None)
    if vendor_code:
        data['sku'] = vendor_code
    if getattr(product, 'brand', None):
        data['brand'] = {
            '@type': 'Brand',
            'name': product.brand.name,
        }
    photo = product.get_photo() if hasattr(product, 'get_photo') else None
    if not photo and subcat and hasattr(subcat, 'get_photo'):
        photo = subcat.get_photo()
    if photo and getattr(photo, 'url', None):
        data['image'] = _abs_url(request, photo.url)

    price = getattr(product, 'price', None)
    if price and price > 0:
        data['offers'] = {
            '@type': 'Offer',
            'url': url,
            'priceCurrency': 'RUB',
            'price': str(price),
            'availability': (
                'https://schema.org/InStock'
                if getattr(product, 'is_in_stock', False)
                else 'https://schema.org/PreOrder'
            ),
        }
    return _render_json_ld(data)
