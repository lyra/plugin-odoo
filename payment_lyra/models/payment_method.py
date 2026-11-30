# coding: utf-8
#
# Copyright Lyra Network.
# This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.

from odoo import models


class PaymentMethodLyra(models.Model):
    _inherit = 'payment.method'

    def _lyra_limit_checkout_inline_providers(self, providers):
        # Choose only among methods and providers already eligible for this checkout.
        eligible = self.env['payment.provider']
        for method in self:
            eligible |= method._get_gateway_checkout_providers(providers)

        inline_providers = eligible.filtered(
            lambda provider: provider.code == 'lyra' and provider._should_build_inline_form()
        ).sorted(key=lambda provider: (provider.sequence, provider.id))

        return providers - inline_providers[1:]

    def _get_gateway_checkout_providers(self, providers):
        self.ensure_one()
        if 'provider_id' in self._fields:
            return self.provider_id & providers

        compatible = self.provider_ids.filtered(lambda provider: provider in providers)
        if self.code in ('lyra', 'lyramulti'):
            return compatible

        # Generated gateways share this hook and delegate other gateway codes.
        parent = getattr(super(), '_get_gateway_checkout_providers', None)

        # Keep all compatible providers when no parent hook is available.
        return parent(providers) if parent else compatible

    def _deduplicate_by_code(self, report=None):
        # Odoo 20 normally keeps only one provider for each payment method code.
        if 'provider_id' in self._fields:
            lyra_methods = self.filtered(lambda method: method.provider_id.code in ('lyra', 'lyramulti'))
        else:
            lyra_methods = self.filtered(
                lambda method: method.code in ('lyra', 'lyramulti')
                and method.provider_ids.filtered(lambda provider: provider.code in ('lyra', 'lyramulti'))
            )

        other_methods = super(PaymentMethodLyra, self - lyra_methods)._deduplicate_by_code(
            report=report
        )

        return (other_methods | lyra_methods)._sort_by_display_order()
