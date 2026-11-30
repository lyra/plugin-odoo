/** @odoo-module */

/**
 * Copyright © Lyra Network.
 * This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.
 *
 * @author    Lyra Network (https://www.lyra.com/)
 * @copyright Copyright © Lyra Network
 * @license   http://www.gnu.org/licenses/agpl.html GNU Affero General Public License (AGPL v3)
 */

let popin = false;
let sdkPromise;
let preparationId = 0;
let displayPromise = Promise.resolve();
const themeScripts = new Map();

function getKR() {
    if (typeof KR === 'undefined') {
        throw new Error('Lyra Collect: KR is undefined.');
    }

    return KR;
}

function loadScript(url, attributes = {}) {
    return new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = url;
        Object.entries(attributes).forEach(([name, value]) => script.setAttribute(name, value));
        script.onload = resolve;
        script.onerror = () => {
            script.remove();
            reject(new Error('Lyra Collect: unable to load payment script.'));
        };
        document.head.appendChild(script);
    });
}

async function loadEmbeddedAssets(values) {
    if (!sdkPromise) {
        sdkPromise = loadScript(values.javascript_url, {
            'kr-public-key': values.public_key,
            'kr-post-url-success': values.return_url,
            'kr-post-url-refused': values.return_url,
            'kr-language': values.language,
        }).catch(error => {
            sdkPromise = undefined;
            throw error;
        });
    }

    await sdkPromise;

    if (!themeScripts.has(values.theme_script_url)) {
        themeScripts.set(values.theme_script_url, loadScript(values.theme_script_url).catch(error => {
            themeScripts.delete(values.theme_script_url);
            throw error;
        }));
    }

    await themeScripts.get(values.theme_script_url);
}

export function lyraCheckAmount(root = document) {
    const amountTotalSummary = root.querySelector?.('#amount_total_summary') || document.querySelector('#amount_total_summary');
    if (!amountTotalSummary) {
        return () => {};
    }

    const observer = new MutationObserver(() => {
        const checkedRadio = root.querySelector('input[name="o_payment_radio"][data-provider-code="lyra"]:checked');
        updateInlineForm(checkedRadio);
    });

    observer.observe(amountTotalSummary, { characterData: true, childList: true, subtree: true });

    return () => observer.disconnect();
}

export function lyraCheckInstallmentPayment(root = document) {
    const scope = root.closest?.('#pay_with') || root;
    if (!scope.querySelector('#o_payment_installments_tab')) {
        return () => {};
    }

    const onClick = () => {
        const checkedRadio = root.querySelector('input[name="o_payment_radio"][data-provider-code="lyra"]:checked');
        updateInlineForm(checkedRadio);
    };

    const tabs = scope.querySelectorAll('#o_payment_installments_tab, #o_payment_full_tab');
    tabs.forEach(tab => tab.addEventListener('click', onClick));

    return () => tabs.forEach(tab => tab.removeEventListener('click', onClick));
}

export function lyraHidePreMessage(root = document) {
    for (const paymentOption of root.querySelectorAll('input[data-provider-code="lyra"]')) {
        const parent = paymentOption.parentElement?.parentElement?.parentElement;
        const message = parent?.children[1];
        const inlineForm = parent?.nextElementSibling;
        if (message && inlineForm?.querySelector('[name="lyra-embedded-wrapper"]')) {
            message.textContent = '';
        }
    }
}

export async function lyraPrepareInlineForm(inlineValues, root = document) {
    const currentPreparation = ++preparationId;
    const isSelected = () => {
        const radio = root.querySelector('input[name="o_payment_radio"]:checked');
        return currentPreparation === preparationId &&
            Number(radio?.dataset.providerId) === inlineValues.provider_id;
    };

    await loadEmbeddedAssets(inlineValues);

    if (!isSelected()) {
        return false;
    }

    var deliveryCarrier = document.querySelector('#delivery_carrier');
    if (deliveryCarrier !== null) {
        localStorage.removeItem('lyraFormToken');
        localStorage.removeItem('lyraFormTokenData');
    }

    // If there is already a stored token, check if payment data has changed.
    var formToken = getLyraItem('lyraFormToken');
    var tokenData = getLyraItem('lyraFormTokenData');
    if ((formToken !== null) && (tokenData === JSON.stringify(inlineValues))) {
        console.log('Payment details did not change on method display. Use the existing token.');
    } else {
        const response = await fetch('/payment/lyra/createFormToken', {
            method: "POST",
            headers: {
                "Content-Type":"application/json",
            },
            body: JSON.stringify(inlineValues),
        });

        if (!response.ok) {
            throw new Error('Lyra Collect: unable to create payment token.');
        }

        await response.json().then(async data => {
            if (!isSelected()) {
                return;
            }

            if (!data.formToken || data.formToken === 'NO_UPDATE') {
                throw new Error('Lyra Collect: unable to create payment token.');
            }

            formToken = data.formToken;
            setLyraItem('lyraFormToken', formToken, 15*60*1000);
            setLyraItem('lyraFormTokenData', JSON.stringify(inlineValues), 15*60*1000);
        });
    }
    // The SDK is global: serialize updates and discard responses for old selections.
    const display = displayPromise.then(async () => {
        if (isSelected()) {
            await lyraDisplayEmbeddedForm(formToken, inlineValues, root, isSelected);
        }
    });

    displayPromise = display.catch(() => {});
    await display;

    return isSelected();
}

async function lyraDisplayEmbeddedForm(formToken, inlineValues, root, isSelected) {
    const KR = getKR();
    await KR.removeForms();
    if (!isSelected()) {
        return;
    }

    let stylesheet = document.getElementById('lyra-embedded-stylesheet');
    if (!stylesheet) {
        stylesheet = document.createElement('link');
        stylesheet.id = 'lyra-embedded-stylesheet';
        stylesheet.rel = 'stylesheet';
        document.head.appendChild(stylesheet);
    }

    stylesheet.href = inlineValues.stylesheet_url;
    const wrapper = root.querySelector(`#lyra-embedded-wrapper-${inlineValues.provider_id}`);
    if (!wrapper) {
        throw new Error('Lyra Collect: embedded payment wrapper not found.');
    }

    wrapper.replaceChildren();
    popin = inlineValues["pop_in"] === "1";
    // Create a div for embedded form.
    let embeddedDiv = document.createElement("div");
    embeddedDiv.setAttribute("class", "kr-smart-form");

    if (inlineValues["pop_in"] === "1") {
        embeddedDiv.setAttribute("kr-popin", "");
    } else {
        embeddedDiv.setAttribute("kr-single-payment-button", "");
    }

    if (inlineValues["entry_mode"] === "embedded_extended_with_logos" || inlineValues["entry_mode"] === "embedded_extended_without_logos") {
        embeddedDiv.setAttribute("kr-card-form-expanded", "");
        if (inlineValues["entry_mode"] === "embedded_extended_without_logos") {
            embeddedDiv.setAttribute("kr-no-card-logo-header", "");
        }
    }

    wrapper.appendChild(embeddedDiv);

    const layout = inlineValues["compact"] === "1" ? 'compact' : 'default';
    var lyraFormConfig = {
        formToken: formToken,
        publicKey: inlineValues.public_key,
        language: inlineValues.language,
        cardForm: { layout: layout },
        smartForm: { layout: layout },
    };

    await KR.setFormConfig(lyraFormConfig);
}

export async function lyraProcessDirectFlow(inlineValues, processingValues) {
    // Bind the submitted token to the newly created transaction, not the checkout preview.
    const KR = getKR();
    const response = await fetch('/payment/lyra/createFormToken', {
        method: "POST",
        headers: {
            "Content-Type":"application/json",
        },
        body: JSON.stringify(processingValues),
    });

    if (!response.ok) {
        throw new Error('Lyra Collect: unable to create payment token. Please refresh the payment details.');
    }

    const data = await response.json();
    if (!data.formToken || data.formToken === 'NO_UPDATE') {
        throw new Error('Lyra Collect: unable to create payment token. Please refresh the payment details.');
    }

    await KR.setFormConfig({ formToken: data.formToken, publicKey: inlineValues.public_key });
    lyraSubmitPayment();
}

export function lyraSubmitPayment() {
    const KR = getKR();
    if (popin) {
        KR.openPopin();
    } else {
        KR.openSelectedPaymentMethod();
    }
}

export function lyraGetInvoiceAmountToPay(paymentForm) {
    const paymentDialog = paymentForm.el.closest("#pay_with");
    const chosenPaymentDetails = paymentDialog
        ? paymentDialog.querySelector(".o_btn_payment_tab.active")
        : null;

    if (chosenPaymentDetails) {
        const amount = chosenPaymentDetails.id === "o_payment_installments_tab"
            ? parseFloat(paymentForm.paymentContext.invoiceNextAmountToPay)
            : parseFloat(paymentForm.paymentContext.invoiceAmountDue);

        if (Number.isNaN(amount)) {
            return null;
        }

        return amount;
    }

    return null;
}

function setLyraItem(key, value, ttl) {
    let item = {
        value: value,
        expiry: ttl ? Date.now() + ttl : null
    };

    localStorage.setItem(key, JSON.stringify(item));
}

function getLyraItem(key) {
    let item = localStorage.getItem(key);

    if (!item) {
        return null;
    }

    try {
        item = JSON.parse(item);
    } catch (e) {
        return null;
    }

    // Compare the expiry time of the item with the current time.
    if (item.expiry && Date.now() > item.expiry) {
        // If the item is expired, delete the item from storage and return null
        localStorage.removeItem(key);

        return null;
    }

    return item.value;
}

function updateInlineForm(checkedRadio) {
    if (checkedRadio && checkedRadio.checked) {
        console.log("Amount to pay has changed. We may have to re-create the form token.");
        checkedRadio.checked = false;
        checkedRadio.click();
    }
}