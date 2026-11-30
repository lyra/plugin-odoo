# coding: utf-8
#
# Copyright © Lyra Network.
# This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.
#
# Author:    Lyra Network (https://www.lyra.com)
# Copyright: Copyright © Lyra Network
# License:   http://www.gnu.org/licenses/agpl.html GNU Affero General Public License (AGPL v3)

import logging
import pprint

from odoo import http
from odoo.http import request
from odoo.exceptions import ValidationError
from ..helpers import tools

_logger = logging.getLogger(__name__)

def _process_payment_data(tx, data):
    # Odoo 20: _record(data), Odoo 19: _process(provider_code, data), Odoo 17-18: _handle_notification_data(provider_code, data).
    if hasattr(tx, '_record'):
        return tx._record(data)

    if hasattr(tx, '_process'):
        return tx._process(tx.provider_code, data)

    return tx._handle_notification_data(tx.provider_code, data)

class LyraController(http.Controller):
    _notify_url = '/payment/lyra/ipn'
    _return_url = '/payment/lyra/return'

    def _check_rest_response(self, post_data, provider, flow):
        key = provider._lyra_get_rest_password() if flow == 'ipn' else provider._lyra_get_rest_sha256_key()
        if provider.code != 'lyra' or not key or not tools.check_hash(post_data, key):
            raise ValidationError('Lyra Collect: invalid REST signature for provider %s.' % provider.id)

    def _get_return_url(self, result, **pdt_data):
        return_url = pdt_data.pop('return_url', '')

        if not return_url:
            return_url = '/payment/process' if result else '/shop/cart'

        return return_url

    def _check_return_method(self, provider):
        if request.httprequest.method != 'GET':
            return

        if getattr(provider, 'lyra_return_mode', None) == 'POST':
            _logger.warning(
                'Lyra Collect: GET used on return endpoint while provider %s is configured for POST return mode.',
                provider.id
            )
            raise ValidationError('Lyra Collect: invalid HTTP method for provider %s return mode.' % provider.id)

    @http.route(
        _return_url, type='http', auth='public', methods=['POST', 'GET'], csrf=False,
        save_session=False
    )
    def lyra_return_from_checkout(self, **pdt_data):
        # Check payment result and create transaction.
        _logger.info('Lyra Collect: customer returns to shop with data %s', pprint.pformat(pdt_data))

        try:
            is_rest = False
            data = pdt_data

            # Check the type of integration.
            if tools.check_rest_response(pdt_data):
                data = tools.convert_rest_result(pdt_data)
                data['is_rest'] = '1'
                is_rest = True

            # Call the Lyra lookup directly: other providers' overrides of _get_tx_from_notification_data may not chain to ours.
            tx_sudo = request.env['payment.transaction'].sudo()._lyra_get_tx_from_notification_data(data)
            self._check_return_method(tx_sudo.provider_id)

            if is_rest:
                self._check_rest_response(pdt_data, tx_sudo.provider_id, 'return')

            # Record and process the notification data via Odoo payment pipeline.
            _process_payment_data(tx_sudo, data)
        except ValidationError:
            _logger.exception("Lyra Collect: Unable to handle the return notification data; skipping to acknowledge.")

        # Redirect the user to the status page.
        return request.redirect('/payment/status')

    @http.route(_notify_url, type='http', auth='public', methods=['POST'], csrf=False,
        save_session=False
    )
    def lyra_ipn(self, **post):
        # Check payment result and create transaction.
        _logger.info('Lyra Collect: entering IPN _get_tx_from_notification with post data %s', pprint.pformat(post))

        try:
            is_rest = False
            data = post

            # Check the type of integration.
            if tools.check_rest_response(post):
                if not tools.order_cycle_closed(post):
                    return 'Payment failure.'

                data = tools.convert_rest_result(post)
                data['is_rest'] = '1'
                is_rest = True

            result = request.env['payment.transaction'].sudo()._lyra_get_tx_from_notification_data(data)

            if is_rest:
                self._check_rest_response(post, result.provider_id, 'ipn')

            if (data.get('vads_trans_status') == 'ABANDONED') or (data.get('vads_trans_status') == 'CANCELED') and (data.get('vads_order_status') == 'UNPAID') and (data.get('vads_order_cycle') == 'CLOSED'):
                return 'Payment abandoned.'

            # Record and process the notification data via Odoo payment pipeline.
            _process_payment_data(result, data)
        except ValidationError: # Acknowledge the notification to avoid getting spammed.
            _logger.exception("Lyra Collect: Unable to handle the IPN notification data; skipping to acknowledge.")
            return 'Bad request received.'

        return 'Payment processed, order has been updated.' if result else 'An error occurred while processing payment.'