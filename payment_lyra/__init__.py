# coding: utf-8
#
# Copyright © Lyra Network.
# This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.
#
# Author:    Lyra Network (https://www.lyra.com)
# Copyright: Copyright © Lyra Network
# License:   http://www.gnu.org/licenses/agpl.html GNU Affero General Public License (AGPL v3)

from . import controllers
from . import models

from .helpers import constants
from odoo.addons.payment import setup_provider, reset_payment_provider

import base64

from odoo.tools import file_open

ACCESS_MODELS = ['lyra.card', 'lyra.language']

def _read_image(path):
    with file_open(path, 'rb') as image_file:
        return base64.b64encode(image_file.read()).decode('ascii')

def _create_payment_methods(env, provider_code):
    """
    Create the payment methods of a provider.

    The link between methods and providers differs between Odoo versions (provider_ids up to 19,
    mandatory provider_id from 20), so methods cannot be declared in a static XML file.
    """
    provider = env.ref('payment_lyra.payment_provider_' + provider_code, raise_if_not_found=False)
    if not provider:
        return

    method_model = env['payment.method'].with_context(active_test=False)
    single_provider = 'provider_id' in method_model._fields

    for key, provider_key, name, code, primary_key, active, image in constants.LYRA_PAYMENT_METHODS:
        xmlid = 'payment_lyra.payment_method_' + key
        if provider_key != provider_code or env.ref(xmlid, raise_if_not_found=False):
            continue

        values = {
            'name': name,
            'code': code,
            'sequence': 1000,
            'active': active,
            'image': _read_image(image),
            'support_tokenization': False,
            'support_express_checkout': False
        }

        if primary_key:
            values['primary_payment_method_id'] = env.ref('payment_lyra.payment_method_' + primary_key).id

        if single_provider:
            values['provider_id'] = provider.id
        elif not primary_key:
            values['provider_ids'] = [(6, 0, [provider.id])]

        method = method_model.create(values)
        env['ir.model.data']._update_xmlids([{'xml_id': xmlid, 'record': method, 'noupdate': True}])

def _deactivate_default_inactive_methods(env):
    # From Odoo 20, activating a provider activates all brands of its primary methods.
    if 'provider_id' not in env['payment.method']._fields:
        return

    for key, provider_key, name, code, primary_key, active, image in constants.LYRA_PAYMENT_METHODS:
        method = env.ref('payment_lyra.payment_method_' + key, raise_if_not_found=False)
        if method and not active and method.active:
            method.active = False

def _setup_access_rules(env):
    """
    Grant system administrators full access to Lyra models.

    Odoo 20 replaced ir.model.access (CSV file) by ir.access, so access rules cannot be declared in a static CSV file.
    """
    group = env.ref('base.group_system')
    for model_name in ACCESS_MODELS:
        model = env['ir.model']._get(model_name)
        if 'ir.access' in env:
            access_model = env['ir.access'].sudo()
            values = {'operation': 'crud'}
        else:
            access_model = env['ir.model.access'].sudo()
            values = {'perm_read': True, 'perm_write': True, 'perm_create': True, 'perm_unlink': True}

        if access_model.search([('model_id', '=', model.id), ('group_id', '=', group.id)], limit=1):
            continue

        values.update({'name': model_name + '.system', 'model_id': model.id, 'group_id': group.id})
        access_model.create(values)

def _set_test_state(env, provider_code):
    # Up to Odoo 19, providers are disabled by default. Odoo 20 removed the "state" field.
    if 'state' not in env['payment.provider']._fields:
        return

    provider = env.ref('payment_lyra.payment_provider_' + provider_code, raise_if_not_found=False)
    if provider and provider.state == 'disabled':
        provider.state = 'test'

def post_init_hook(env):
    _create_payment_methods(env, 'lyra')

    if constants.LYRA_PLUGIN_FEATURES.get('multi') == True:
        _create_payment_methods(env, 'lyramulti')

    _setup_access_rules(env)

    _set_test_state(env, 'lyra')
    setup_provider(env, 'lyra')

    if constants.LYRA_PLUGIN_FEATURES.get('multi') == True:
        _set_test_state(env, 'lyramulti')
        setup_provider(env, 'lyramulti')

    _deactivate_default_inactive_methods(env)

def uninstall_hook(env):
    reset_payment_provider(env, 'lyra')

    if constants.LYRA_PLUGIN_FEATURES.get('multi') == True:
        reset_payment_provider(env, 'lyramulti')