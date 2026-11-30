# coding: utf-8
#
# Copyright © Lyra Network.
# This file is part of Lyra Collect plugin for Odoo. See COPYING.md for license details.
#
# Author:    Lyra Network (https://www.lyra.com)
# Copyright: Copyright © Lyra Network
# License:   http://www.gnu.org/licenses/agpl.html GNU Affero General Public License (AGPL v3)

from odoo import api

from odoo.addons.payment_lyra import _setup_access_rules

def migrate(cr, version):
    # Access rules are no more declared in a CSV file, make sure they exist after an upgrade.
    env = api.Environment(cr, 1, {})

    # Detach the rules formerly loaded from the CSV file, otherwise Odoo deletes them at the end of the upgrade.
    env['ir.model.data'].search([
        ('module', '=', 'payment_lyra'),
        ('model', 'in', ['ir.model.access', 'ir.access']),
    ]).unlink()

    _setup_access_rules(env)
