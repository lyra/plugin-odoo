# coding: utf-8
#
# Copyright © Lyra Network.
# This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.
#
# Author:    Lyra Network (https://www.lyra.com)
# Copyright: Copyright © Lyra Network
# License:   http://www.gnu.org/licenses/agpl.html GNU Affero General Public License (AGPL v3)

from datetime import datetime
import logging
import re

from odoo import models, api, fields, _
from odoo.addons.payment import utils as payment_utils
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare, float_round

from ..helpers import tools

_logger = logging.getLogger(__name__)

class TransactionLyra(models.Model):
    _inherit = 'payment.transaction'

    lyra_trans_status = fields.Char('Transaction status')
    lyra_card_brand = fields.Char('Means of payment')
    lyra_card_number = fields.Char('Card number')
    lyra_expiration_date = fields.Char('Expiration date')
    lyra_auth_result = fields.Char('Authorization result')
    lyra_raw_data = fields.Text(string='Transaction log', readonly=True)

    lyra_html_3ds = fields.Char('3D Secure HTML')

    lyra_statuses = {
        'success': ['AUTHORISED', 'CAPTURED', 'ACCEPTED', 'PARTIALLY_AUTHORISED'],
        'pending': ['AUTHORISED_TO_VALIDATE', 'WAITING_AUTHORISATION', 'WAITING_AUTHORISATION_TO_VALIDATE', 'INITIAL', 'UNDER_VERIFICATION', 'WAITING_FOR_PAYMENT', 'PRE_AUTHORISED', 'SUSPENDED', 'PENDING', 'REFUND_TO_RETRY', 'CAPTURE_PENDING'],
        'cancel': ['ABANDONED', 'NOT_CREATED', 'CANCELLED']
    }

    # --------------------------------------------------
    # FORM RELATED METHODS
    # --------------------------------------------------

    def _get_specific_rendering_values(self, processing_values):
        """ Override of payment to return Lyra specific rendering values. """
        res = super()._get_specific_rendering_values(processing_values)
        if self.provider_code not in ['lyra', 'lyramulti']:
            return res

        values = self.provider_id.lyra_form_generate_values(processing_values)

        for key in values.keys():
            if key.startswith('vads_') and values[key] != '':
               values[key] = values[key].decode('utf-8')

        partner_first_name, partner_last_name = payment_utils.split_partner_name(self.partner_name)

        values.update({
            'vads_cust_id': str(self.partner_id.id) or '',
            'vads_cust_first_name': partner_first_name and partner_first_name[0:62] or '',
            'vads_cust_last_name': partner_last_name and partner_last_name[0:62] or '',
            'vads_cust_address': self.partner_address and self.partner_address[0:254] or '',
            'vads_cust_zip': self.partner_zip and self.partner_zip[0:62] or '',
            'vads_cust_city': self.partner_city and self.partner_city[0:62] or '',
            'vads_cust_state': self.partner_state_id.code and self.partner_state_id.code[0:62] or '',
            'vads_cust_country': self.partner_country_id.code and self.partner_country_id.code.upper() or '',
            'vads_cust_email': self.partner_email and self.partner_email[0:126] or '',
            'vads_cust_phone': self.partner_phone and self.partner_phone[0:31] or '',
        })

        # Set shipping info.
        try:
            shipping_address = self.sale_order_ids[0].partner_shipping_id

            partner_shipping_first_name, partner_shipping_last_name = payment_utils.split_partner_name(shipping_address.name) or ('', '')
            partner_ship_to_street = shipping_address.street and shipping_address.street[0:62] or ''
            partner_ship_to_zip = shipping_address.zip and shipping_address.zip[0:62] or ''
            partner_ship_to_city = shipping_address.city and shipping_address.city[0:62] or ''
            partner_ship_to_state = shipping_address.state_id.name and shipping_address.state_id.name[0:62] or ''
            partner_ship_to_country = shipping_address.country_id.code and shipping_address.country_id.code.upper() or ''
            partner_ship_to_phone_num = shipping_address.phone and shipping_address.phone[0:31] or ''

        except Exception:
            partner_shipping_first_name = values['vads_cust_first_name']
            partner_shipping_last_name = values['vads_cust_last_name']
            partner_ship_to_street = values['vads_cust_address'] and values['vads_cust_address'][0:62] or ''
            partner_ship_to_zip = values['vads_cust_zip']
            partner_ship_to_city = values['vads_cust_city']
            partner_ship_to_state = values['vads_cust_state']
            partner_ship_to_country = values['vads_cust_country']
            partner_ship_to_phone_num = values['vads_cust_phone']

        values.update({
            'vads_ship_to_first_name': partner_shipping_first_name and partner_shipping_first_name[0:62] or '',
            'vads_ship_to_last_name': partner_shipping_last_name and partner_shipping_last_name[0:62] or '',
            'vads_ship_to_street': partner_ship_to_street,
            'vads_ship_to_zip': partner_ship_to_zip,
            'vads_ship_to_city': partner_ship_to_city,
            'vads_ship_to_state': partner_ship_to_state,
            'vads_ship_to_country': partner_ship_to_country,
            'vads_ship_to_phone_num': partner_ship_to_phone_num
        })

        self._lyra_add_cart_products(values)

        values['lyra_product_fields'] = {
            key: value for key, value in values.items()
            if key.startswith('vads_product_') or key == 'vads_nb_products'
        }

        values['lyra_signature'] = self.provider_id._lyra_generate_sign(self, values)
        values['api_url'] = self.provider_id.lyra_get_form_action_url()
        return values

    def _lyra_add_cart_products(self, values):
        sale_order = self.sale_order_ids[:1]
        is_invoice = False

        if sale_order:
            entity = sale_order
        else:
            invoices = self.invoice_ids[:1] if 'invoice_ids' in self._fields else self.env['account.move']
            if not invoices:
                invoices = self.env['account.move'].sudo().search([('transaction_ids', 'in', self.ids)], limit=1)

            entity = invoices
            is_invoice = bool(invoices)

        if not entity:
            return

        lines = entity.invoice_line_ids if is_invoice else entity.order_line
        quantity_field = 'quantity' if is_invoice else 'product_uom_qty'
        currency = entity.currency_id
        for line in lines:
            if line.display_type not in (False, None, 'product') or not line.product_id:
                continue

            quantity = int(line[quantity_field])
            if quantity <= 0:
                continue

            discount = line.discount if 'discount' in line._fields else 0
            unit_price = line.price_unit * (1 - discount / 100.0)
            tax_field = 'tax_ids' if 'tax_ids' in line._fields else 'tax_id'
            tax_details = line[tax_field].compute_all(
                unit_price,
                currency,
                quantity=1,
                product=line.product_id,
                partner=entity.partner_id,
            )

            price_excluded = tax_details['total_excluded']
            amount = int(float_round(
                currency.round(price_excluded) * (10 ** currency.decimal_places),
                precision_digits=0,
            ))

            if amount <= 0:
                continue

            tax_amount = tax_details['total_included'] - price_excluded
            vat = '{:.4f}'.format(tax_amount / price_excluded * 100 if price_excluded else 0)
            label = re.sub(r'[<>"+-]', ' ', line.name or '')[:255]

            added = self.provider_id._lyra_add_product(
                values,
                label,
                amount,
                quantity,
                line.product_id.id,
                vat=vat,
            )

            if not added:
                _logger.warning('Lyra redirect cart product omitted: generated fields failed validation.')

    def _lyra_get_tx_from_notification_data(self, notification_data):
        is_rest, shasign, status, reference = notification_data.get('is_rest'), notification_data.get('signature'), notification_data.get('vads_trans_status'), notification_data.get('vads_ext_info_order_ref') or notification_data.get('vads_order_id')
        if not reference or not status or (not shasign and not is_rest):
            error_msg = 'Lyra Collect : received bad data'
            _logger.error(error_msg)

            raise ValidationError(error_msg)

        domain = [('provider_code', 'in', ['lyra', 'lyramulti'])]
        provider_id = notification_data.get('vads_ext_info_provider_id')
        if provider_id:
            try:
                provider_id = int(provider_id)
            except (TypeError, ValueError):
                raise ValidationError(_('Invalid Lyra provider ID.'))

            domain.append(('provider_id', '=', provider_id))

        if is_rest and not notification_data.get('vads_ext_info_order_ref'):
            is_invoice = notification_data.get('vads_ext_info_is_invoice')
            if is_invoice and is_invoice == 'true':
                invoice = self.env['account.move'].sudo().search([('payment_reference', '=', notification_data.get('vads_order_id'))]).exists()
                transactions = invoice.transaction_ids.filtered_domain(domain)
                if transactions:
                    tx = transactions[:1]
                    reference = tx.reference
                else:
                    tx = self.search(domain + [('reference', '=', reference)])
            else:
                sale_order = self.env['sale.order'].sudo().search([('name', '=', notification_data.get('vads_order_id'))]).exists()
                transactions = sale_order.transaction_ids.filtered_domain(domain)
                if transactions:
                    tx = transactions[:1]
                    reference = tx.reference
                else:
                    tx = self.search(domain + [('reference', '=', reference)])
        else:
            tx = self.search(domain + [('reference', '=', reference)])

        if not tx or len(tx) > 1:
            error_msg = 'Lyra Collect: received data for reference {}'.format(reference)
            if not tx:
                error_msg += '; no order found'
            else:
                error_msg += '; multiple order found'

            _logger.error(error_msg)
            raise ValidationError(error_msg)

        # Verify signature.
        if shasign:
            shasign_check = tx.provider_id._lyra_generate_sign('out', notification_data)
            if shasign_check.upper() != shasign.upper():
                error_msg = 'Lyra Collect: invalid signature, received {}, computed {}, for data {}'.format(shasign, shasign_check, notification_data)
                _logger.info(error_msg)

                raise ValidationError(error_msg)

        return tx

    def _get_tx_from_notification_data(self, provider_code, notification_data):
        if provider_code in ['lyra', 'lyramulti']:
            return self._lyra_get_tx_from_notification_data(notification_data)

        # Delegate to the next override in the chain so other modules (e.g. other providers) are not bypassed.
        parent = super()
        if hasattr(parent, '_get_tx_from_notification_data'):
            return parent._get_tx_from_notification_data(provider_code, notification_data)

        return self._search_by_reference(provider_code, notification_data)

    def _handle_notification_data(self, provider_code, notification_data):
        if hasattr(super(), '_handle_notification_data') and callable(getattr(super(), '_handle_notification_data')):
            return super()._handle_notification_data(provider_code, notification_data)

        tx = self._get_tx_from_notification_data(provider_code, notification_data)
        tx._process_notification_data(notification_data)

        return tx

    def _apply_updates(self, payment_data):
        """Override of `payment` to update the transaction based on the payment data."""
        if self.provider_code not in ['lyra', 'lyramulti']:
            return super()._apply_updates(payment_data)

        self._process_notification_data(payment_data)

    def _extract_amount_data(self, payment_data):
        """Override of payment to extract the amount and currency from the payment data."""
        if self.provider_code not in ['lyra', 'lyramulti']:
            return super()._extract_amount_data(payment_data)

        currency_num = payment_data['vads_currency']
        currency = tools.find_currency_by_num(currency_num)
        if currency is None:
            _logger.error('Unsupported currency with numeric code {}.'.format(currency_num))
            raise ValidationError(_('Currency with numeric code {} is not supported.').format(currency_num))

        # Amount in cents.
        k = int(currency[2])
        amount = round(int(payment_data['vads_amount']) / (10 ** k), 2)

        return {
            'amount': amount,
            'currency_code': currency[0]
        }

    def _process_notification_data(self, notification_data):
        if hasattr(super(), '_process_notification_data') and callable(getattr(super(), '_process_notification_data')):
            super()._process_notification_data(notification_data)

        if self.provider_code not in ['lyra', 'lyramulti']:
            return

        # Idempotency guard for concurrent return/IPN callbacks on the same transaction.
        if self.state in ('done', 'cancel'):
            _logger.info('Lyra Collect: skip duplicate notification for transaction %s already in state %s.', self.reference, self.state)

            return

        html_3ds = _('3DS authentication: ')
        if notification_data.get('vads_threeds_status') == 'Y':
            html_3ds += _('YES')
            html_3ds += '<br />' + _('3DS certificate: ') + notification_data.get('vads_threeds_cavv')
        else:
            html_3ds += _('NO')

        expiry = ''
        if notification_data.get('vads_expiry_month') and notification_data.get('vads_expiry_year'):
            expiry = notification_data.get('vads_expiry_month').zfill(2) + '/' + notification_data.get('vads_expiry_year')

        values = {
            'provider_reference': notification_data.get('vads_trans_uuid'),
            'lyra_raw_data': '{}'.format(notification_data),
            'lyra_html_3ds': html_3ds,
            'lyra_trans_status': notification_data.get('vads_trans_status'),
            'lyra_card_brand': notification_data.get('vads_card_brand'),
            'lyra_card_number': notification_data.get('vads_card_number'),
            'lyra_expiration_date': expiry,
        }

        status = notification_data.get('vads_trans_status')
        if status in self.lyra_statuses['success']:
            self.with_context(payment_safe_write=True).write(values)
            self.with_context(payment_safe_write=True)._set_done()
        elif status in self.lyra_statuses['pending']:
            self.with_context(payment_safe_write=True).write(values)
            self.with_context(payment_safe_write=True)._set_pending()
        elif status in self.lyra_statuses['cancel']:
            self.with_context(payment_safe_write=True).write({
                'state_message': 'Payment for transaction #%s is cancelled (%s).' % (self.reference, notification_data.get('vads_result')),
            })
            self.with_context(payment_safe_write=True)._set_canceled()
        else:
            auth_result = notification_data.get('vads_auth_result')
            auth_message = _('See the transaction details for more information ({}).').format(auth_result)

            error_msg = 'Lyra Collect payment error, transaction status: {}, authorization result: {}.'.format(status, auth_result)
            _logger.info(error_msg)

            values.update({
                'state_message': 'Payment for transaction #%s is refused (%s).' % (self.reference, notification_data.get('vads_result')),
                'lyra_auth_result': auth_message,
            })

            self.with_context(payment_safe_write=True).write(values)
            self.with_context(payment_safe_write=True)._set_error('Payment for transaction #%s is refused.' % (self.reference))
