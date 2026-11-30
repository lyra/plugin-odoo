# coding: utf-8
#
# Copyright © Lyra Network.
# This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.
#
# Author:    Lyra Network (https://www.lyra.com)
# Copyright: Copyright © Lyra Network
# License:   http://www.gnu.org/licenses/agpl.html GNU Affero General Public License (AGPL v3)

import logging
import base64
import requests
import json
import re

from odoo.tools import float_round
from odoo import http, _
from odoo.exceptions import ValidationError
from odoo.http import request

from ..helpers import tools, constants
_logger = logging.getLogger(__name__)

_PRODUCT_LABEL_REGEX = re.compile(r'[^A-Z0-9ÁÀÂÄÉÈÊËÍÌÎÏÓÒÔÖÚÙÛÜÇ ]', re.IGNORECASE)

class LyraRestController(http.Controller):
    def _lyra_check_cart_is_ready_to_be_paid(self, sale_order):
        legacy_check = getattr(sale_order, '_check_cart_is_ready_to_be_paid', None)
        if legacy_check:
            legacy_check()
            return

        # Odoo 20 validates the complete checkout flow through its checkout steps.
        if sale_order.state == 'cancel':
            raise ValidationError(_('The order has been cancelled.'))

        checkout_steps = sale_order.env['website.checkout.step'].with_context(
            website_id=sale_order.website_id.id
        )

        if checkout_steps.validate_checkout_progress('/shop/payment/transaction', sale_order):
            raise ValidationError(
                sale_order._join_alert_messages()
                or _('Your cart is not ready to be paid, please verify previous steps.')
            )

    @http.route("/payment/lyra/createFormToken", type="http", auth='public', methods=['POST'], csrf=False)
    def lyra_refresh_form_token(self, **post):
        try:
            processing_values = json.loads(request.httprequest.data.decode('utf-8'))
        except ValueError:
            _logger.info('Lyra Collect: invalid payload on createFormToken endpoint.')
            return json.dumps({ "formToken": False })

        if not isinstance(processing_values, dict):
            return json.dumps({ "formToken": False })

        provider_id = processing_values.get("provider_id")
        currency_id = processing_values.get("currency_id")
        if not provider_id or not currency_id:
            return json.dumps({ "formToken": False })

        payment_provider = request.env['payment.provider'].sudo().browse(provider_id).exists()
        if not payment_provider or payment_provider.code not in ['lyra', 'lyramulti']:
            return json.dumps({ "formToken": False })

        is_invoice = False
        cart_entity = False

        # On payment method selection, we have only order ID.
        if "order_id" in processing_values or "invoice_id" in processing_values:
            is_invoice = True if "invoice_id" in processing_values else False
            processed_values = payment_provider.lyra_generate_values(processing_values)
            if not processed_values:
                return json.dumps({ "formToken": False })

            if is_invoice:
                cart_entity = request.env['account.move'].sudo().search([('id', '=', processing_values["invoice_id"])], limit=1).exists()
            else:
                cart_entity = request.env['sale.order'].sudo().search([('id', '=', processing_values["order_id"])], limit=1).exists()
        else:
            # On payment submit, we have transaction data.
            reference = processing_values.get("reference")
            if not reference:
                return json.dumps({ "formToken": False })

            payment_transaction = request.env['payment.transaction'].sudo().search([('reference', '=', reference), ('provider_id', '=', payment_provider.id)], limit=1).exists()
            if not payment_transaction:
                return json.dumps({ "formToken": False })

            if len(payment_transaction.sale_order_ids) > 0:
                sale_order = payment_transaction.sale_order_ids[0]
                cart_entity = sale_order
                try:
                    self._lyra_check_cart_is_ready_to_be_paid(sale_order)
                except ValidationError as error:
                    _logger.warning('Lyra Collect: cart validation failed for order %s: %s', sale_order.id, error)
                    return json.dumps({ "formToken": False })

                # Check amount coherence.
                compare_amounts = cart_entity.currency_id.compare_amounts
                if (compare_amounts(float(processing_values['amount']), cart_entity.amount_total)):
                    return json.dumps({ "formToken": "NO_UPDATE" })
            else:
                invoices = payment_transaction.invoice_ids if 'invoice_ids' in payment_transaction._fields else request.env['account.move']
                if not invoices:
                    invoices = request.env['account.move'].sudo().search([('transaction_ids', 'in', payment_transaction.ids)], limit=1)

                if invoices:
                    cart_entity = invoices[0]
                    is_invoice = True

            processed_values = payment_transaction._get_specific_rendering_values(processing_values)
            if not processed_values:
                return json.dumps({ "formToken": False })

            index = reference.find("-")
            if index < 0:
                order_id = reference
            else:
                order_id = reference[:index]

            processed_values["vads_order_id"] = order_id

        currency_data = payment_provider._lyra_get_currency(currency_id)
        if not currency_data:
            return json.dumps({ "formToken": False })

        currency = currency_data[0]

        params = self.generate_form_token_data(processed_values, payment_provider, currency, is_invoice, cart_entity)
        form_token = self.lyra_create_form_token(params, payment_provider)
        return json.dumps({ "formToken": form_token })

    def generate_form_token_data(self, values, payment_provider, currency, is_invoice, cart_entity):
        if not values:
            return {}

        params = {
            "amount": values["vads_amount"],
            "currency": currency,
            "orderId": values["vads_order_id"],
            "customer": {
                "email": values["vads_cust_email"],
                "reference": values["vads_cust_id"],
                "billingDetails": {
                    "firstName": values["vads_cust_first_name"],
                    "lastName": values["vads_cust_last_name"],
                    "address": values["vads_cust_address"],
                    "zipCode": values["vads_cust_zip"],
                    "state": values["vads_cust_state"],
                    "city": values["vads_cust_city"],
                    "phoneNumber": values["vads_cust_phone"],
                    "country": values["vads_cust_country"],
                    "language": values["vads_language"],
                },
                "shippingDetails": {
                    "firstName": values["vads_ship_to_first_name"],
                    "lastName": values["vads_ship_to_last_name"],
                    "address": values["vads_ship_to_street"],
                    "zipCode": values["vads_ship_to_zip"],
                    "city": values["vads_ship_to_city"],
                    "state": values["vads_ship_to_state"],
                    "phoneNumber": values["vads_ship_to_phone_num"],
                    "country": values["vads_ship_to_country"],
                },
                "shoppingCart": {
                    "cartItemInfo": self._get_cart_data(cart_entity, is_invoice)
                }
            },
            "transactionOptions": {
                "cardOptions": {
                    "paymentSource": "EC"
                }
            },
            "contrib": values["vads_contrib"],
            "metadata": {
                "is_invoice": is_invoice,
                "provider_id": str(payment_provider.id),
                "order_ref": values.get("vads_ext_info_order_ref") or "",
            }
        }

        validation_mode = payment_provider.lyra_validation_mode
        if validation_mode == "1":
            params["transactionOptions"]["cardOptions"]["manualValidation"] = "YES"
        elif validation_mode == "0":
            params["transactionOptions"]["cardOptions"]["manualValidation"] = "NO"

        capture_delay = payment_provider.lyra_capture_delay
        if capture_delay and capture_delay.isdigit():
            params["transactionOptions"]["cardOptions"]["captureDelay"] = capture_delay

        retry = payment_provider.lyra_embedded_payment_attempts
        if retry and retry.isdigit():
            params["transactionOptions"]["cardOptions"]["retry"] = retry

        cards = payment_provider._lyra_get_embedded_payment_means()
        if cards != []:
            params['paymentMethods'] = tuple(cards)

        return params

    def _get_cart_data(self, entity, is_invoice):
        if not entity:
            return []

        currency = entity.currency_id
        lines = entity.invoice_line_ids if is_invoice else entity.order_line
        cart_items = []
        for line in lines:
            if line.display_type not in (False, 'product') or not line.product_id:
                continue

            quantity_field = 'quantity' if is_invoice else 'product_uom_qty'
            quantity = int(line[quantity_field])
            discount = line.discount if 'discount' in line._fields else 0
            unit_price = line.price_unit * (1 - discount / 100.0)
            tax_field = 'tax_ids' if 'tax_ids' in line._fields else 'tax_id'
            taxes = line[tax_field]
            tax_details = taxes.compute_all(
                unit_price,
                currency,
                quantity=1,
                product=line.product_id,
                partner=entity.partner_id,
            )
            price_excluded = tax_details['total_excluded']
            tax_amount = tax_details['total_included'] - price_excluded
            vat_rate = tax_amount / price_excluded * 100 if price_excluded else 0
            product_amount = int(float_round(
                currency.round(price_excluded) * (10 ** currency.decimal_places),
                precision_digits=0,
            ))

            cart_items.append({
                'productLabel': _PRODUCT_LABEL_REGEX.sub(' ', line.name or '')[:255],
                'productRef': line.product_id.id,
                'productQty': quantity,
                'productAmount': product_amount,
                'productVat': '{:.4f}'.format(vat_rate),
            })

        return cart_items

    def lyra_create_form_token(self, values, payment_provider):
        if not values:
            return False

        try:
            identification = payment_provider.lyra_site_id + ":" + payment_provider._lyra_get_rest_password()
            headers = {
                "Authorization": "Basic " + base64.b64encode((identification.encode('utf-8'))).decode('utf-8'),
                "Content-Type": "application/json"
            }

            request_url = constants.LYRA_PARAMS.get('REST_URL') + 'V4/Charge/CreatePayment'

            response = requests.post(url = request_url, json = values, headers = headers)
            if response.json().get("status") != "SUCCESS":
                _logger.error("Error while creating form token: " + response.json().get("answer", {}).get("errorMessage") + "(" + response.json().get("answer", {}).get("errorCode") + ").")
                if "detailedErrorMessage" in response.json().get("answer", {}) and response.json().get("answer", {}).get("detailedErrorMessage") is not None:
                    _logger.error("Detailed message: " + response.json().get("answer", {}).get("detailedErrorMessage") + "(" + response.json().get("answer", {}).get("detailedErrorCode") + ").")
            else:
                msg = ""
                if "orderId" in values:
                    msg = " for order #" + values['orderId']

                _logger.info("Form token created successfully {} with data: {}".format(msg, values))

                return response.json().get("answer", {}).get("formToken")
        except Exception as exc:
            _logger.error(exc)

        return False