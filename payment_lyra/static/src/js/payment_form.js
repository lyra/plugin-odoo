/** @odoo-module */

/**
 * Copyright © Lyra Network.
 * This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.
 *
 * @author    Lyra Network (https://www.lyra.com/)
 * @copyright Copyright © Lyra Network
 * @license   http://www.gnu.org/licenses/agpl.html GNU Affero General Public License (AGPL v3)
 */

import paymentForm from '@payment/js/payment_form';
import { _t } from '@web/core/l10n/translation';

import { lyraCheckAmount,
         lyraHidePreMessage,
         lyraPrepareInlineForm,
         lyraProcessDirectFlow,
         lyraSubmitPayment,
         lyraGetInvoiceAmountToPay,
         lyraCheckInstallmentPayment
} from '@payment_lyra/js/payment_utils';

paymentForm.include({
    async start() {
        await this._super(...arguments);

        this._lyraCleanupAmount = lyraCheckAmount(this.el);
        this._lyraCleanupInstallments = lyraCheckInstallmentPayment(this.el);
        lyraHidePreMessage(this.el);
    },

    destroy() {
        this._lyraCleanupAmount?.();
        this._lyraCleanupInstallments?.();
        this._super(...arguments);
    },

    _lyraGetInlineValues() {
        const radio = this.el.querySelector('input[name="o_payment_radio"]:checked');
        const inlineForm = radio ? this._getInlineForm(radio) : null;
        const lyraInlineForm = inlineForm?.querySelector('[name="o_lyra_element_container"]');
        if (!lyraInlineForm) {
            return null;
        }

        return JSON.parse(
            lyraInlineForm.dataset['lyraInlineFormValues']
        );
    },

    async _prepareInlineForm(providerId, providerCode, paymentOptionId, paymentMethodCode, flow) {
        if (providerCode !== 'lyra' || paymentMethodCode !== 'lyra') {
            await this._super(...arguments);

            return;
        }

        const inlineValues = this._lyraGetInlineValues();
        if (!inlineValues) {
            await this._super(...arguments);

            return;
        }

        this._lyraCanProcessPayment = true;

        const invoiceAmountToPay = lyraGetInvoiceAmountToPay(this);
        if (invoiceAmountToPay !== null) {
            this.paymentContext.amount = invoiceAmountToPay;
            inlineValues.amount = invoiceAmountToPay;
        }

        if (document.querySelector('#delivery_carrier')) {
            inlineValues.forceUpdate = '1';
        }

        this._disableButton(false);

        try {
            if (!await lyraPrepareInlineForm(inlineValues, this.el)) {
                return;
            }

            this._setPaymentFlow('direct');
        } catch (error) {
            const radio = this.el.querySelector('input[name="o_payment_radio"]:checked');
            if (Number(radio?.dataset.providerId) !== providerId) {
                return;
            }

            this._setPaymentFlow('redirect');
            this._displayErrorDialog(
                _t("Payment form unavailable"),
                _t("You will be redirected to the payment page when you continue.")
            );
            console.error('Lyra Collect:', error);
        }

        this._enableButton();
    },

    async _processDirectFlow(providerCode, paymentOptionId, paymentMethodCode, processingValues) {
        if (providerCode !== 'lyra') {
            await this._super(...arguments);

            return;
        }

        if (!this._lyraCanProcessPayment) {
            return;
        }

        var inlineValues = this._lyraGetInlineValues();
        try {
            await lyraProcessDirectFlow(inlineValues, processingValues);
            this._lyraCanProcessPayment = false;
        } catch (error) {
            this._displayErrorDialog(_t("Payment processing failed"), error.message);
        } finally {
            this._enableButton();
        }
    },

    async _initiatePaymentFlow(providerCode, paymentOptionId, paymentMethodCode, flow) {
        if (providerCode == "lyra" && flow === 'direct' && !this._lyraCanProcessPayment) {
            lyraSubmitPayment();
            this._enableButton();
            this._lyraCanProcessPayment = false;

            return;
        }

        await this._super(...arguments);
    }
});