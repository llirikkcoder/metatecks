import re

from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.safestring import mark_safe
from django.views.generic import ListView, DetailView

from apps.catalog.models import (
    Attribute, Brand, Category, SubCategory, ProductModel, Product, ProductPhoto, ProductVideo
)


PRODUCTS_PAGINATE_BY = 8


# -- категории и подкатегории --

class CatalogHomeView(ListView):
    template_name = 'catalog.html'
    context_object_name = 'categories'

    def get_queryset(self, **kwargs):
        return Category.objects.filter(is_shown=True).prefetch_related('sub_categories')


class CategoryView(DetailView):
    template_name = 'category.html'
    context_object_name = 'cat'

    def get_object(self, **kwargs):
        return get_object_or_404(Category, slug=self.kwargs['category'], is_shown=True)

    def get_data(self):
        """
        Получаем:
        - список моделей и минимальных цен
        - список популярных товаров
        """
        # 1) список моделей и минимальных цен
        category = self.object
        subcat_prices = {}
        subcat_hits = {}
        subcat_attrs = {}

        SUB_CATEGORIES = list(category.shown_children)
        for m in SUB_CATEGORIES:
            subcat_attrs[m.id] = m.attr_products_ids
            _models = m.shown_models.filter(price__gt=0)
            if _models.exists():
                _cheap = _models.order_by('price').first()
                if _cheap:
                    subcat_prices[m.id] = _cheap.price
            _products = m.shown_products.all()
            if _products.exists():
                subcat_hits[m.id] = _products.filter(is_popular=True).exists()

        SUB_CATEGORIES = sorted(SUB_CATEGORIES, key=lambda x: x.id in subcat_prices, reverse=True)

        # 2) список популярных товаров
        ATTRIBUTES = Attribute.get_attributes_dict()
        # сначала товары в наличии, внутри групп — вперемешку
        popular_products = Product.objects.filter(is_shown=True, is_popular=True, category=category)
        with_popular = popular_products.exists()
        if with_popular:
            popular_products = popular_products.select_related('model').prefetch_related('stock_balance')\
                                               .order_by('-is_in_stock', '?')[:7]

        # 3) карусель обычных товаров под «Хитами»
        other_products = Product.objects.filter(
            is_shown=True, is_popular=False, category=category,
            model__is_shown=True, sub_category__is_shown=True,
        ).select_related('model').prefetch_related('stock_balance').order_by('-is_in_stock', '?')[:12]
        other_products = list(other_products)

        return {
            'sub_categories': SUB_CATEGORIES,
            'subcat_prices': subcat_prices,
            'subcat_hits': subcat_hits,
            'subcat_attrs': subcat_attrs,
            'attributes': ATTRIBUTES,
            'popular_products': popular_products,
            'with_popular_products': with_popular,
            'other_products': other_products,
        }

    def get_context_data(self, **kwargs):
        data = self.get_data()
        data.update(super().get_context_data(**kwargs))
        return data


class SubCategoryView(DetailView):
    TEMPLATES = {
        'default': 'sub_category.html',
        'ajax': 'include/products_container.html',
        'ajax_offset': 'include/products_list.html',
    }
    context_object_name = 'subcat'
    force_filter = False
    paginate_by = PRODUCTS_PAGINATE_BY
    with_model = False
    with_brand = False

    def _get_offset(self):
        self.offset = None
        _offset = self.request.GET.get('offset')
        if _offset:
            try:
                self.offset = int(_offset)
            except ValueError:
                pass

    def get_dynamic_seo(self):
        subcat = self.object
        filter_text = self.get_filter_display_text()
        base_title = subcat.get_meta_title()
        base_h1 = subcat.get_h1()
        return {
            'dynamic_title': f"{base_title}{filter_text}" if filter_text else base_title,
            'dynamic_h1': f"{base_h1}{filter_text}" if filter_text else base_h1,
            'dynamic_description': f"{subcat.get_meta_desc()}{filter_text}" if filter_text else subcat.get_meta_desc(),
        }

    def _get_ajax_response(self, response):
        _paginator = self.paginator
        res = {
            'html': response.rendered_content,
            'offset': self.offset,
            'has_more': _paginator.get('has_more', False),
            'new_offset': _paginator.get('new_offset', None),
            'seo': self.get_dynamic_seo(),
        }
        return JsonResponse(res)

    def get(self, request, *args, **kwargs):
        self._get_offset()
        self.with_offset = bool(self.offset)
        response = super().get(request, *args, **kwargs)
        if request.is_ajax:
            return self._get_ajax_response(response)
        return response

    def get_template_names(self):
        TEMPLATES = self.TEMPLATES
        return (
            TEMPLATES['default']
            if not self.request.is_ajax
            else TEMPLATES['ajax_offset']
            if self.with_offset
            else TEMPLATES['ajax']
        )

    def get_object(self, **kwargs):
        subcat = get_object_or_404(
            SubCategory, slug=self.kwargs['sub_category'], category__slug=self.kwargs['category'], is_shown=True
        )
        self.model = None
        if self.with_model:
            self.model = get_object_or_404(ProductModel, sub_category=subcat, id=self.kwargs['model_id'], is_shown=True)
        return subcat

    def _get_attr_filter(self, attr, attr_values):
        lookups = []
        values = []

        attr_slug = attr.attrs_slug
        attr_type = attr.attr_type

        # - фильтр по вариантам атрибута
        if attr.with_options:
            option_ids = attr.options.values_list('id', flat=True)
            for value in [x for x in attr_values if x.startswith('o')]:
                try:
                    v = int(value[1:])
                    if v in option_ids:
                        lookups.append(Q(**{f'model__attrs__{attr_slug}': v}))
                        values.append(v)
                except ValueError:
                    pass

        # - фильтр по вариантам для фильтра
        elif attr.filter_options.count():
            options = {o.id: o for o in attr.filter_options.all()}
            option_ids = options.keys()
            for value in [x for x in attr_values if x.startswith('f')]:
                try:
                    v = int(value[1:])
                    if v in option_ids:
                        _option = options[v]
                        lookups.append(_option.get_filter_q(attr_slug, attr_type))
                        values.append(v)
                except ValueError:
                    pass

        # - фильтр по значениям
        else:
            for value in attr_values:
                try:
                    if attr_type == 'int':
                        v = int(value)
                    elif attr_type == 'float':
                        v = float(value.replace(',', '.'))
                    elif attr_type == 'number':
                        # приведение как в apps/third_party/cml/sync.py при синхронизации с 1С
                        _value = value.replace(' ', '').replace(',', '.')
                        v = float(_value) if '.' in _value else int(_value)
                    else:
                        v = value
                    lookups.append(Q(**{f'model__attrs__{attr_slug}': v}))
                    values.append(v)
                except ValueError:
                    pass

        query = None
        if lookups:
            query = lookups[0]
            for q in lookups[1:]:
                query |= q

        return query, values

    def filter(self, qs):
        self.f = {}
        self.brand = None
        GET = self.request.GET

        # Собираем Q-объекты для комбинированной фильтрации через OR
        brand_filters = []

        # фильтр по бренду
        brand_ids = []
        if self.with_brand:
            self.brand = get_object_or_404(Brand, slug=self.kwargs['brand'])
            brand_ids = [self.brand.id]
        if 'brand' in GET:
            brand_ids.extend(GET.get('brand', '').split('_'))

        # фильтр по модели техники (machine model)
        mm_param = GET.get('mm', '')
        mm_brand_ids = set()  # ID брендов, у которых выбраны конкретные модели

        if mm_param:
            mm_queries = []
            for pair in mm_param.split('__'):
                parts = pair.split('|', 1)
                if len(parts) == 2:
                    brand_name, model_name = parts[0].strip(), parts[1].strip()
                    if brand_name and model_name:
                        try:
                            brand_obj = Brand.objects.get(name__iexact=brand_name)
                            mm_brand_ids.add(brand_obj.id)
                        except Brand.DoesNotExist:
                            brand_obj = None
                        if brand_name.lower() == 'прочее':
                            q = Q(name__icontains=f'({model_name})')
                            if brand_obj:
                                q &= Q(brand=brand_obj)
                            mm_queries.append(q)
                        else:
                            search_text = f'({brand_name} {model_name})'
                            mm_queries.append(Q(name__icontains=search_text))
            if mm_queries:
                combined = mm_queries[0]
                for q in mm_queries[1:]:
                    combined |= q
                brand_filters.append(combined)
                self.f['mm'] = mm_param

        # Фильтр по брендам БЕЗ конкретных моделей
        if brand_ids:
            try:
                brand_ids = [int(x) for x in brand_ids if x]
                # Исключаем бренды, у которых выбраны конкретные модели через dropdown
                filtered_brand_ids = [bid for bid in brand_ids if bid not in mm_brand_ids]
                if filtered_brand_ids:
                    brand_filters.append(Q(brand_id__in=filtered_brand_ids))
                self.f['brand'] = brand_ids
                if not self.with_brand and len(brand_ids) == 1:
                    self.brand = Brand.objects.get(id=brand_ids[0])
            except BaseException:
                pass

        # Применяем комбинированные фильтры через OR
        if brand_filters:
            combined_filter = brand_filters[0]
            for f in brand_filters[1:]:
                combined_filter |= f
            qs = qs.filter(combined_filter)

        # фильтры по первому и второму атрибутам
        for f_key, attr in (('attr', self.attr), ('second_attr', self.second_attr)):
            if not attr:
                continue
            attr_slug = attr.slug
            if attr_slug in GET:
                attr_values = GET.get(attr_slug, '').split('_')
                attr_filter, parsed_values = self._get_attr_filter(attr, attr_values)
                if attr_filter:
                    try:
                        qs = qs.select_related('model').filter(attr_filter)
                        self.f[f_key] = parsed_values
                    except BaseException:
                        pass

        return qs

    def paginate_products(self, products, products_count):
        # if self.with_filter is False:
        #     return {}

        offset = self.offset or 0
        _page_size = self.paginate_by

        _next_index = offset + _page_size
        self.products = products[offset:_next_index]
        has_more = products_count > _next_index
        new_offset = offset + _page_size

        return {
            'offset': offset,
            'has_more': has_more,
            'new_offset': new_offset,
        }

    def get_data(self):
        """
        Получаем:
        - включен фильтр или нет
        - данные о подкатегории для вывода на странице
        - список товаров
        - список популярных товаров
        """
        # - список атрибутов
        ATTRIBUTES = Attribute.get_attributes_dict()

        # - категория, подкатегория, модель
        subcat = self.object
        category = subcat.category
        model = self.model

        # - атрибуты в фильтре
        self.attr = attr = subcat.attribute_in_filter
        self.second_attr = second_attr = subcat.second_attribute_in_filter

        # - список моделей и товаров
        self.all_models = subcat.shown_models
        self.all_products = all_products = subcat.shown_products
        if self.with_model:
            self.all_products = all_products = all_products.filter(model=model)

        # - фильтрация товаров
        self.products = self.filter(all_products)
        self.with_filter = bool(self.with_model or self.f)
        products_count = self.products.count()

        # - пагинация товаров
        self.paginator = self.paginate_products(self.products, products_count)

        # - список популярных товаров
        popular_products = None
        with_popular = False

        if self.with_filter is False:
            popular_products = all_products.filter(is_popular=True)
            with_popular = popular_products.exists()
            if with_popular:
                popular_products = popular_products.select_related('model').prefetch_related('stock_balance')\
                                                   .order_by('-is_in_stock', '?')[:7]

        # Формируем текст выбранных фильтров для заголовка
        filter_display_text = self.get_filter_display_text()
        seo = self.get_dynamic_seo()

        return {
            'with_filter': self.with_filter,
            'attributes': ATTRIBUTES,
            'cat': category,
            'with_model': self.with_model,
            'model': model,
            'attr': attr,
            'second_attr': second_attr,
            'products_count': products_count,
            'products': self.products,
            'brand': self.brand,
            'paginator': self.paginator,
            'popular_products': popular_products,
            'with_popular_products': with_popular,
            'filter_display_text': filter_display_text,
            'dynamic_title': seo['dynamic_title'],
            'dynamic_h1': seo['dynamic_h1'],
            'dynamic_description': seo['dynamic_description'],
        }

    def _get_is_chosen(self, attr_name, value):
        values = self.f.get(attr_name, [])
        return value in values or str(value) in values

    def get_filter_display_text(self):
        """
        Формирует текст выбранных фильтров для отображения в заголовке.
        Формат: (параметр значение1, значение2, …)
        Бренды выводятся без названия параметра.
        """
        if not self.f:
            return ''

        parts = []

        # Фильтры по атрибутам
        for f_key, attr in (('attr', self.attr), ('second_attr', self.second_attr)):
            if f_key not in self.f or not attr:
                continue
            attr_values = self.f[f_key]
            attr_name = attr.name
            attr_display = []

            if attr.with_options:
                options = {o.id: o.name for o in attr.options.all()}
                for val in attr_values:
                    if val in options:
                        attr_display.append(str(options[val]))
            elif attr.filter_options.count():
                options = {o.id: o.name for o in attr.filter_options.all()}
                for val in attr_values:
                    if val in options:
                        attr_display.append(str(options[val]))
            else:
                unit = f' {attr.unit}' if attr.unit else ''
                attr_display = [f'{val}{unit}' for val in attr_values]

            if attr_display:
                parts.append(f'{attr_name} {", ".join(attr_display)}')

        # Фильтр по моделям техники
        if 'mm' in self.f:
            mm_param = self.f['mm']
            mm_display = []
            for pair in mm_param.split('__'):
                p = pair.split('|', 1)
                if len(p) == 2:
                    mm_display.append(f'{p[0]} {p[1]}')
            if mm_display:
                parts.append(', '.join(mm_display))

        # Фильтр по брендам (без названия параметра)
        if 'brand' in self.f:
            brand_ids = self.f['brand']
            brands = Brand.objects.filter(id__in=brand_ids).values_list('name', flat=True)
            if brands:
                parts.extend(brands)

        if parts:
            return f' ({", ".join(parts)})'

        return ''

    def get_extra_data(self):
        """
        Получаем:
        - варианты атрибутов для фильтра
        - список фото и видео
        - абсолютный путь к странице
        """
        all_models = self.all_models
        all_products = self.all_products
        attr = self.attr

        # - товары: минимальная цена
        price = None
        _cheap = all_models.filter(price__gt=0).order_by('price').first()
        if _cheap:
            price = _cheap.price

        # - варианты в фильтре: бренд
        brands = Brand.objects.filter(id__in=all_products.values_list('brand_id', flat=True))
        brand_options = []
        for b in brands:
            brand_products = all_products.filter(brand=b)

            # Парсим модели техники из названия товара: "... для погрузчика (Brand Model)"
            machine_models = set()
            brand_lower = b.name.strip().lower()
            is_other_brand = brand_lower == 'прочее'
            for p in brand_products.only('name'):
                m = re.search(r'\((.+)\)\s*$', p.name)
                if not m:
                    continue
                text = m.group(1).strip()
                # Убираем название бренда — остаётся модель техники
                if text.lower().startswith(brand_lower):
                    model = text[len(b.name.strip()):].strip()
                    if model and not model.startswith('('):
                        machine_models.add(model)
                elif is_other_brand and text and not text.startswith('('):
                    # В «Прочее» собраны разные марки, поэтому в скобках оставляем марку + модель целиком
                    machine_models.add(text)

            brand_options.append({
                'value': b.id,
                'name': b.name,
                'is_chosen': self._get_is_chosen('brand', b.id),
                'models': sorted(machine_models) if len(machine_models) > 1 else [],
            })
        BRAND_ATTR_SLUG = Brand.get_attr_slug()

        # - варианты в фильтре: атрибуты
        attr_options = self._build_attr_options(attr, 'attr')
        second_attr_options = self._build_attr_options(self.second_attr, 'second_attr')

        # - список фото и видео
        photos = ProductPhoto.objects.filter(
            photo__gt='', is_shown=True, show_on_subcategory=True, model__in=all_models
        ).order_by('model', 'order', 'id')
        videos = ProductVideo.objects.filter(
            video__gt='', is_shown=True, show_on_subcategory=True, model__in=all_models
        ).exclude(video__startswith='http').order_by('model', 'order', 'id')

        # - путь до страницы (для передачи в filter.js)
        # Путь должен быть относительным: с полным адресом (домен из настроек)
        # AJAX-запросы фильтра и «показать еще» уходят на чужой домен и ломаются
        # на любом другом хосте (www, старый домен, поддомены городов).
        absolute_path = self.object.get_absolute_url()

        # - список slug у брендов (для передачи в filter.js)
        brand_slugs = {b.id: b.slug for b in brands}

        return {
            'price': price,
            'attr_options': attr_options,
            'second_attr_options': second_attr_options,
            'brand_options': brand_options,
            'BRAND_ATTR_SLUG': BRAND_ATTR_SLUG,
            'photos': photos,
            'videos': videos,
            'absolute_path': absolute_path,
            'brand_slugs': brand_slugs,
        }

    def _build_attr_options(self, attr, filter_key):
        if not attr:
            return []
        _options = attr.options.all() if attr.with_options else attr.filter_options.all()
        if _options:
            return [
                {
                    'value': f'o{o.id}' if attr.with_options else f'f{o.id}',
                    'name': o.name,
                    'is_chosen': self._get_is_chosen(filter_key, o.id),
                }
                for o in _options
            ]
        _values = self.all_models.values_list(f'attrs__{attr.attrs_slug}', flat=True)
        _values = sorted(set(_values) - {None})
        _unit = f' {attr.unit_html}' if attr.unit else ''
        return [
            {
                'value': v,
                'name': mark_safe(f'{v}{_unit}'),
                'is_chosen': self._get_is_chosen(filter_key, v),
            }
            for v in _values
        ]

    def get_context_data(self, **kwargs):
        data = self.get_data()
        if not self.request.is_ajax:
            data.update(self.get_extra_data())
        data.update(super().get_context_data(**kwargs))
        return data
