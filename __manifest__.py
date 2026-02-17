# -*- coding: utf-8 -*-
{
    'name': "Product Brand Scraper",
    "version": "18.0.1.0.0",
    "category": "Inventory/Productivity",
    "summary": "Fetch and update product images from brand websites",
    'description': "Fetch and update product images from brand websites",
    'author': 'G MONTERREY INDUSTRIAL',
    'company': 'G MONTERREY INDUSTRIAL',
    'maintainer': 'G MONTERREY INDUSTRIAL',
    'website': 'https://www.grupomi.com',
    'depends': ['stock', 'website_sale'],
    'data': [
        'data/actions.xml',

    ],
    'license': 'LGPL-3',
    'external_dependencies': {
        'python': ['requests', 'beautifulsoup4'],
    }

}
