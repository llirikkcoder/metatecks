from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.third_party.bitrix24.services import (
    _build_deal_fields,
    create_lead_from_callback,
)


class Bitrix24FieldsTests(TestCase):

    @override_settings(BITRIX24_ASSIGNED_BY_ID='1028', BITRIX24_LEAD_TITLE='Заявка с сайта metateks.ru')
    @patch('apps.third_party.bitrix24.services.Bitrix24Client.call')
    def test_callback_lead_uses_assigned_by_and_custom_title(self, mock_call):
        mock_call.return_value = {'result': 555}
        callback = SimpleNamespace(
            id=42,
            name='Иван',
            phone='+7 (999) 111-22-33',
            created_at=timezone.now(),
            user=None,
            is_synced_with_b24=False,
            save=lambda **kwargs: None,
        )
        create_lead_from_callback(callback)

        method, payload = mock_call.call_args[0]
        self.assertEqual(method, 'crm.lead.add')
        self.assertEqual(payload['fields']['TITLE'], 'Заявка с сайта metateks.ru')
        self.assertEqual(payload['fields']['ASSIGNED_BY_ID'], '1028')
        self.assertEqual(payload['fields']['NAME'], 'Иван')

    @override_settings(BITRIX24_ASSIGNED_BY_ID='1028')
    def test_deal_fields_use_assigned_by_and_distinct_order_title(self):
        order = SimpleNamespace(
            id=77,
            number='10077',
            total_cost=150000,
            is_paid=False,
            payment_method='cash',
            comment='',
            active_payment=None,
        )
        fields = _build_deal_fields(order)
        self.assertEqual(fields['TITLE'], 'Заказ № 10077')
        self.assertEqual(fields['ASSIGNED_BY_ID'], '1028')
