# -*- coding: utf-8 -*-
from odoo import models, fields, _
import json
from odoo.exceptions import ValidationError
import requests
import random
import base64
from bs4 import BeautifulSoup
import logging
import time
from markupsafe import Markup

_logger = logging.getLogger(__name__)


class ProductTemp(models.Model):
    _inherit = 'product.template'

    scrapped = fields.Boolean('Scrapped')
    last_scrapped_date = fields.Datetime('Last scraped on')
    image_url = fields.Char()
    source_url = fields.Char('Product Page URL')
    height = fields.Float('Height')
    length = fields.Float('Length')
    depth = fields.Float('Depth')

    def replace_space_with_percent(self, text):
        return (text or "").replace(" ", "%20")

    def get_brand_name(self):
        self.ensure_one()
        brand = ''
        complete_name = self.categ_id.complete_name
        if complete_name:
            parts = [p.strip() for p in complete_name.split('/') if p.strip()]
            if parts:
                brand = parts[0].upper()
                _logger.debug("Catch brand", brand)
        return brand

    def get_brand_url(self):
        self.ensure_one()
        # Determine code
        code = self.replace_space_with_percent(self.default_code)
        print("code",code)
        _logger.debug("Catch code", code)
        if not code:
            raise ValidationError(_("Reference code is missing."))
        brand = self.get_brand_name()
        brand_url_dict = {
            'ALLEN BRADLEY': f'https://www.rockwellautomation.com/es-mx/products/details.{code}.html',
            'SIEMENS': f'https://sieportal.siemens.com/es-mx/products-services/detail/{code}?tree=CatalogTree',
            'PILZ': f'https://www.pilz.com/eshop/b2b/publicinit.do?product={code}',
            'MITSUBISHI': f'https://shop1.us.mitsubishielectric.com/es/products/{code}',
            'BALLUFF': f'https://www.balluff.com/es-mx/products/{code}',
            'IFM': f'https://www.ifm.com/mx/es/product/{code}',
            'TURCK': f'https://www.turck.com.mx/es/product/{code}',
            'FESTO': f'https://www.festo.com/mx/es/a/{code}',
            'BANNER ENGINEERING': f'https://www.bannerengineering.com/mx/es/products/part.{code}.html',
            'SICK': f'https://www.sick.com/mx/es/search?text={code}'
        }
        _logger.debug("Catch brand url", brand_url_dict.get(brand))
        return brand_url_dict.get(brand)

    def get_user_agents(self):
        # Allow User-Agent configuration (one per line) via ir.config_parameter
        param = self.env['ir.config_parameter'].sudo().get_param(
            'product_brand_scraper.user_agents', '')
        if param:
            uas = [ua.strip() for ua in param.splitlines() if ua.strip()]
            if uas:
                return uas
        # Updated default fallback
        return [
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 13_6) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15',
        ]

    def _record_scrapping_date(self):
        # Odoo 18: Store in UTC and let the view apply the timezone
        # Avoid manual TZ manipulation; use server time
        self.scrapped = True
        self.last_scrapped_date = fields.Datetime.now()

    def _check_brand(self, expected_brand):
        self.ensure_one()
        if self.get_brand_name() != expected_brand:
            raise ValidationError(_(
                "This action can only be used for products under the '%(brand)s' brand. "
                "Please make sure the product's parent category is '%(brand)s'."
            ) % {'brand': expected_brand})

    def _get_headers(self):
        return {
            "User-Agent": random.choice(self.get_user_agents()),
            "Accept": "*/*",
            "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }

    def _get_session(self):
        session = requests.Session()
        session.headers.update(self._get_headers())
        return session

    def rotate_proxies(self, proxies):
        # Rotate the list of proxies
        random.shuffle(proxies)

    def get_proxies(self):
        # Odoo 18: evitar scrapping externo para proxies.
        # Leer lista configurable (una por línea) desde ir.config_parameter.
        param = self.env['ir.config_parameter'].sudo().get_param('product_brand_scraper.proxy_list', '')
        proxies = [p.strip() for p in param.splitlines() if p.strip()]
        self.rotate_proxies(proxies)
        return proxies

    def make_request(self, url, headers, proxies, user_agents):
        headers = headers.copy() if headers else {}
        proxies_dict = None
        proxy_used = None
        response = None

        # Start: Handle no proxies configured (Server IP fallback)
        if not proxies:
            _logger.info("No proxies configured. Using server IP.")
            headers['User-Agent'] = random.choice(user_agents)
            try:
                response = requests.get(
                    url,
                    headers=headers,
                    proxies=None,
                    timeout=50
                )
                return response, None
            except requests.exceptions.RequestException as e:
                _logger.info("Direct request failed: %s", e)
                return None, None
        # End: Handle no proxies configured

        # Try up to 5 different proxies
        max_attempts = 3
        attempts = 0

        while attempts < max_attempts and proxies:
            attempts += 1
            proxy = proxies.pop(0)
            proxies.append(proxy)
            proxy_used = proxy

            ip, port = proxy.split(':')
            _logger.info('IP used for scrapping (attempt %s/%s): %s', attempts, max_attempts, ip)

            proxies_dict = {
                'http': f'http://{ip}:{port}',
                'https': f'http://{ip}:{port}',
            }

            headers['User-Agent'] = random.choice(user_agents)

            try:
                response = requests.get(
                    url,
                    headers=headers,
                    proxies=proxies_dict,
                    timeout=50
                )

                # If we get a successful response (status 200), return immediately
                if response.status_code == 200:
                    return response, proxy_used

                _logger.info("Request failed with status %s using proxy %s. Retrying...", response.status_code, ip)

            except requests.exceptions.RequestException as e:
                _logger.info("Request exception: %s using proxy %s. Retrying...", e, ip)

        # If all attempts failed, return the last response (or None) and the last proxy used
        return response, proxy_used

    def _download_and_set_image(self, img_url, proxy=None):
        headers = self._get_headers()
        proxies_dict = None

        if proxy:
            ip, port = proxy.split(':')
            proxies_dict = {
                'http': f'http://{ip}:{port}',
                'https': f'http://{ip}:{port}',
            }

        for attempt in range(3):
            try:
                response = requests.get(
                    img_url,
                    headers=headers,
                    proxies=proxies_dict,
                    timeout=40,
                    stream=True
                )

                if response.status_code == 200:
                    content = response.content
                    self.image_1920 = base64.b64encode(content)
                    self.image_url = img_url
                    self._record_scrapping_date()
                    return

            except requests.exceptions.RequestException as e:
                _logger.warning(
                    "Image download failed attempt %s: %s",
                    attempt + 1, e
                )
                time.sleep(1)

        raise ValidationError(_("Failed to download product image."))

    def _post_sync_message(self, brand_name):
        message = Markup(_(
            "<b>Successfully synchronized with %(brand)s Shop</b><br/>"
            "Data retrieved from: <a href='%(url)s' target='_blank'>Product Page</a><br/><br/>"
            "<b>Details:</b>"
            "<ul>"
            "<li><b>Image:</b> %(image_status)s</li>"
            "<li><b>Description:</b> %(description)s</li>"
            "</ul>"
        )) % {
                      'brand': brand_name,
                      'url': self.source_url,
                      'image_status': _("Updated") if self.image_url else _("Not found"),
                      'description': (
                          self.description_ecommerce[:150] + "..."
                          if self.description_ecommerce and len(self.description_ecommerce) > 150
                          else self.description_ecommerce or _("Not found")
                      ),
                  }

        self.message_post(body=message)

    def get_image_from_siemens_mall(self):
        for record in self:
            proxies = self.get_proxies()
            user_agents = self.get_user_agents()

            try:
                record._check_brand('SIEMENS')

                code = self.replace_space_with_percent(record.default_code)
                if not code:
                    raise ValidationError(_("Product code missing."))

                api_url = "https://api.dc.siemens.com/search"

                headers = {
                    "Content-Type": "application/json",
                    "User-Agent": random.choice(user_agents)
                }

                payload = {
                    "operationName": "SearchResultsCatalog",
                    "variables": {
                        "q": code,
                        "filter": {
                            "mediatypes": ["PRODUCT"],
                            "includes": {
                                "languages": [[{"eq": "ES"}]],
                                "regions": [[{"eq": "MX"}]]
                            }
                        },
                        "pagination": {"limit": 1, "offset": 0}
                    },
                    "query": """query SearchResultsCatalog($q: String!, $filter: Filter!, $pagination: Pagination!) {
                      search(q: $q, filter: $filter, pagination: $pagination) {
                        hits {
                          title
                          description
                          url
                          thumbnail(transform: {width: 400, fallback: true})
                        }
                      }
                    }"""
                }

                response = None
                proxy_used = None

                # ---------- Proxy rotation ----------
                max_attempts = 3
                attempts = 0

                if not proxies:
                    _logger.info("No proxies configured. Using server IP.")
                    time.sleep(random.uniform(1, 2))
                    response = requests.post(
                        api_url,
                        json=payload,
                        headers=headers,
                        timeout=30
                    )
                else:
                    while attempts < max_attempts and proxies:
                        attempts += 1

                        proxy = proxies.pop(0)
                        proxies.append(proxy)
                        proxy_used = proxy

                        ip, port = proxy.split(':')
                        proxies_dict = {
                            'http': f'http://{ip}:{port}',
                            'https': f'http://{ip}:{port}',
                        }

                        _logger.info(
                            "Siemens API request using proxy %s (attempt %s/%s)",
                            ip, attempts, max_attempts
                        )

                        time.sleep(random.uniform(1, 2))

                        try:
                            response = requests.post(
                                api_url,
                                json=payload,
                                headers=headers,
                                proxies=proxies_dict,
                                timeout=30
                            )

                            if response.status_code == 200:
                                break

                            _logger.info(
                                "Proxy %s failed with status %s",
                                ip,
                                response.status_code
                            )

                        except requests.exceptions.RequestException as e:
                            _logger.info("Proxy %s failed: %s", ip, e)

                _logger.info(
                    "Response for Siemens product %s: %s",
                    record.name,
                    response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch Siemens product data."))

                data = response.json()
                hits = data.get('data', {}).get('search', {}).get('hits', [])
                if not hits:
                    raise ValidationError(_("No Siemens product found."))

                product_data = hits[0]
                img_url = product_data.get('thumbnail')
                description = product_data.get('description', '')
                product_url = product_data.get('url')

                if img_url:
                    record._download_and_set_image(img_url, proxy_used)

                if product_url:
                    record.source_url = product_url

                if description:
                    record.description_ecommerce = description
                    _logger.info(
                        "Description set for Siemens product %s",
                        record.name
                    )

                record._post_sync_message('SIEMENS')

            except ValidationError:
                raise

            except Exception as e:
                _logger.exception(
                    "Unexpected error while scraping Siemens product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping Siemens product: %s"
                ) % str(e))

    def get_pilz_image_from_shop(self):
        for record in self:
            try:
                record._check_brand('PILZ')

                url = record.get_brand_url()
                if not url:
                    raise ValidationError(_("No valid URL found."))
                record.source_url = url

                proxies = self.get_proxies()
                user_agents = self.get_user_agents()

                headers = {
                    'User-Agent': random.choice(self.get_user_agents())
                }

                proxy_used = None

                # Use proxy if available
                if proxies:
                    response, proxy_used = record.make_request(
                        url, headers, proxies, user_agents
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        url,
                        headers=record._get_headers(),
                        timeout=30
                    )

                _logger.info(
                    "Response for product %s: %s",
                    record.name, response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch Pilz page."))

                soup = BeautifulSoup(response.text, "html.parser")

                img = soup.select_one(
                    "div.carousel.image-gallery__image img.lazyOwl"
                )
                if not img:
                    raise ValidationError(_("Pilz product image not found."))

                img_url = img.get("data-zoom-image")
                if not img_url:
                    raise ValidationError(_("Image src missing."))

                if not img_url.startswith("http"):
                    img_url = "https://www.pilz.com" + img_url

                # Download image using same proxy
                record._download_and_set_image(img_url, proxy_used)
                description = ""
                # Try to get the full description from the product details tab
                product_details_tab = soup.find("div", {"id": "productDetails"})
                if product_details_tab:
                    tabbody = product_details_tab.find_next_sibling("div", class_="tabbody")
                    if tabbody:
                        tab_details = tabbody.select_one(".tab-details p")
                        if tab_details:
                            description = tab_details.get_text(strip=True)
                if not description:
                    short_desc = soup.select_one("div.product-details div.description")
                    if short_desc:
                        description = short_desc.get_text(strip=True)
                        # Remove the "Más" link text if present
                        description = description.replace("Más", "").strip()

                if description:
                    record.description_ecommerce = description
                    _logger.info("Description set for product %s: %s", record.name, description[:100] + "...")
                else:
                    _logger.warning("No description found for product %s", record.name)

                record._post_sync_message('PILZ')

            except ValidationError:
                raise

            except Exception:
                _logger.exception(
                    "Unexpected error while scraping PILZ product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping PILZ product."
                ))

    def get_balluf_data_from_shop(self):
        for record in self:
            try:
                record._check_brand('BALLUFF')

                url = record.get_brand_url()
                if not url:
                    raise ValidationError(_("No valid URL found."))
                record.source_url = url

                proxies = self.get_proxies()
                user_agents = self.get_user_agents()

                headers = {
                    'User-Agent': random.choice(self.get_user_agents())
                }

                proxy_used = None

                # Use proxy if available
                if proxies:
                    response, proxy_used = record.make_request(
                        url, headers, proxies, user_agents
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        url,
                        headers=record._get_headers(),
                        timeout=30
                    )

                _logger.info(
                    "Response for product %s: %s",
                    record.name, response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch Balluff page."))

                soup = BeautifulSoup(response.text, 'html.parser')
                script = soup.find('script', type='application/ld+json')

                if not script:
                    raise ValidationError(_("Balluff JSON schema not found."))

                data = json.loads(script.string)
                img_url = data.get('image')

                if isinstance(img_url, list):
                    img_url = img_url[0]

                if not img_url:
                    raise ValidationError(_("Balluff image URL missing."))

                # Download image using same proxy
                record._download_and_set_image(img_url, proxy_used)
                description = ""

                # Find meta tag with property="og:description"
                og_description = soup.find("meta", property="og:description")
                if og_description and og_description.get("content"):
                    description = og_description["content"].strip()
                    _logger.info("Found og:description for Balluff product %s", record.name)

                # Fallback: if og:description not found, try regular description meta tag
                if not description:
                    meta_description = soup.find("meta", attrs={"name": "description"})
                    if meta_description and meta_description.get("content"):
                        description = meta_description["content"].strip()
                        _logger.info("Found meta description for Balluff product %s", record.name)

                if description:
                    record.description_ecommerce = description
                    _logger.info("Description set for Balluff product %s: %s", record.name, description[:100] + "...")
                else:
                    _logger.warning("No description found for Balluff product %s", record.name)

                record._post_sync_message('BALLUFF')

            except ValidationError:
                raise

            except Exception:
                _logger.exception(
                    "Unexpected error while scraping Balluff product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping Balluff product."
                ))

    def get_ifm_data_from_shop(self):
        for record in self:
            try:
                record._check_brand('IFM')

                url = record.get_brand_url()
                if not url:
                    raise ValidationError(_("No valid URL found."))
                record.source_url = url

                proxies = self.get_proxies()
                user_agents = self.get_user_agents()

                headers = {
                    'User-Agent': random.choice(self.get_user_agents())
                }

                proxy_used = None

                # Use proxy if available
                if proxies:
                    response, proxy_used = record.make_request(
                        url, headers, proxies, user_agents
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        url,
                        headers=record._get_headers(),
                        timeout=30
                    )

                _logger.info(
                    "Response for product %s: %s",
                    record.name, response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch IFM product page."))

                soup = BeautifulSoup(response.text, 'html.parser')
                script = soup.find('script', type='application/ld+json')

                if not script:
                    raise ValidationError(_("IFM JSON-LD schema not found."))

                data = json.loads(script.string)
                img_url = data.get('image')
                description = data.get("description")

                if isinstance(img_url, list):
                    img_url = img_url[0]

                if not img_url:
                    raise ValidationError(_("IFM image URL not found."))

                record._download_and_set_image(img_url, proxy_used)
                if description:
                    record.description_ecommerce = description
                    _logger.info("Description set for IFM product %s: %s", record.name, description[:100] + "...")
                else:
                    _logger.warning("No description found for IFM product %s", record.name)

                record._post_sync_message('IFM')

            except ValidationError:
                raise
            except Exception:
                _logger.exception(
                    "Unexpected error while scraping IFM product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping IFM product."
                ))

    def get_ab_data_from_shop(self):
        for record in self:
            try:
                record._check_brand('ALLEN BRADLEY')

                url = record.get_brand_url()
                if not url:
                    raise ValidationError(_("No valid URL found."))
                record.source_url = url

                proxies = self.get_proxies()
                user_agents = self.get_user_agents()

                headers = {
                    'User-Agent': random.choice(self.get_user_agents())
                }

                proxy_used = None

                # Use proxy if available
                if proxies:
                    response, proxy_used = record.make_request(
                        url, headers, proxies, user_agents
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        url,
                        headers=record._get_headers(),
                        timeout=30
                    )

                _logger.info(
                    "Response for product %s: %s",
                    record.name, response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch AB product page."))

                soup = BeautifulSoup(response.text, 'html.parser')
                script = soup.find('script', type='application/ld+json')

                if not script or not script.string:
                    raise ValidationError(_("AB product schema not found."))

                data = json.loads(script.string)

                # ---------- Description ----------
                description = data.get('description')
                if description:
                    description = description.replace('\n', ' ').strip()
                    record.description_ecommerce = description
                    _logger.info("Description set for product %s: %s", record.name, description[:100] + "...")

                # ---------- Image ----------
                img_url = data.get('image')

                if isinstance(img_url, list):
                    img_url = img_url[0]

                if not img_url:
                    raise ValidationError(_("AB image URL missing."))

                record._download_and_set_image(img_url, proxy_used)
                record._post_sync_message('ALLEN BRADLEY')

            except ValidationError:
                raise

            except Exception:
                _logger.exception(
                    "Unexpected error while scraping AB product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping Allen Bradley product."
                ))

    def get_mitsubishi_data_from_shop(self):
        for record in self:
            proxies = self.get_proxies()

            try:
                record._check_brand('MITSUBISHI')

                url = record.get_brand_url()
                if not url:
                    raise ValidationError(_("No valid URL found."))
                record.source_url = url

                headers = {
                    'User-Agent': random.choice(self.get_user_agents())
                }

                # Use proxy if available, else fallback to direct request
                if proxies:
                    response, proxy_used = record.make_request(
                        url, headers, proxies, self.get_user_agents()
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        url,
                        headers=record._get_headers(),
                        timeout=30
                    )
                    proxy_used = None

                _logger.info(
                    "Response for product %s: %s",
                    record.name, response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch Mitsubishi page."))

                soup = BeautifulSoup(response.text, 'html.parser')
                script = soup.find('script', type='application/ld+json')

                if not script:
                    raise ValidationError(_("Mitsubishi schema not found."))

                data = json.loads(script.string)

                if isinstance(data, list):
                    data = next(
                        (d for d in data if d.get('@type') == 'Product'),
                        {}
                    )

                img_url = data.get('image')
                description = data.get('description', '')

                if isinstance(img_url, list):
                    img_url = img_url[0]

                if not img_url:
                    raise ValidationError(_("Image not found."))

                record._download_and_set_image(img_url, proxy_used)
                record.description_ecommerce = description
                _logger.info("Description set for product %s: %s", record.name, description[:100] + "...")
                record._post_sync_message('MITSUBISHI')

            # Let Odoo show validation errors
            except ValidationError:
                raise

            # Log unexpected errors properly
            except Exception as e:
                _logger.exception(
                    "Unexpected error while scraping Mitsubishi product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping Mitsubishi product."
                ))

    def get_turck_data_from_shop(self):
        for record in self:
            proxies = self.get_proxies()
            try:
                record._check_brand('TURCK')
                url = record.get_brand_url()
                if not url:
                    raise ValidationError(_("No valid URL found."))
                record.source_url = url

                headers = {
                    'User-Agent': random.choice(self.get_user_agents())
                }
                # Use proxy if available, else fallback to direct request
                if proxies:
                    response, proxy_used = record.make_request(
                        url, headers, proxies, self.get_user_agents()
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        url,
                        headers=record._get_headers(),
                        timeout=30
                    )
                    proxy_used = None

                _logger.info(
                    "Response for product %s: %s",
                    record.name, response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch TURCK page."))

                soup = BeautifulSoup(response.text, 'html.parser')

                img = soup.select_one("li.galleryExpertHelper img")
                prodUI = soup.select_one("section.standard ul.prodUl")

                if not img:
                    raise ValidationError(_("Turck product image not found."))

                img_url = img.get("src")
                if not img_url:
                    raise ValidationError(_("Image src missing."))

                img_url = "https://www.turck.com.mx" + img_url
                if prodUI:
                    description = prodUI.decode_contents().strip()
                    record.description_ecommerce = description
                    _logger.info("Description set for product %s: %s", record.name, description[:100] + "...")

                record._download_and_set_image(img_url, proxy_used)
                record._post_sync_message('TURCK')
            # Let Odoo show validation errors
            except ValidationError:
                raise

            # Log unexpected errors properly
            except Exception as e:
                _logger.exception(
                    "Unexpected error while scraping TURCK product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping TURCK product: %s"
                ) % str(e))

    def get_sick_data_from_shop(self):
        for record in self:
            proxies = self.get_proxies()

            try:
                record._check_brand('SICK')

                code = self.replace_space_with_percent(record.default_code)
                if not code:
                    raise ValidationError(_("Product code is missing."))

                api_url = (
                    "https://www.sick.com/api/fact-finder/search/esMX-sick"
                    f"?query={code}&filter=DefType%3AProductVariant"
                )

                headers = record._get_headers()
                user_agents = self.get_user_agents()

                # Use proxy if available
                if proxies:
                    response, proxy_used = record.make_request(
                        api_url,
                        headers,
                        proxies,
                        user_agents
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        api_url,
                        headers=headers,
                        timeout=30
                    )
                    proxy_used = None

                _logger.info(
                    "Response for product %s: %s",
                    record.name,
                    response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch SICK data from API."))

                try:
                    data = response.json()
                except json.JSONDecodeError:
                    raise ValidationError(_("Invalid JSON response from SICK API."))

                if not data.get('hits'):
                    raise ValidationError(_("Product not found in SICK API."))

                first_hit = data['hits'][0]
                master_values = first_hit.get('masterValues', {})
                # print("master",master_values)

                img_urls = master_values.get('DefPictureUrl', [])
                def_url = master_values.get('DefUrl')
                if def_url:
                    product_url = f"https://www.sick.com{def_url}"
                    record.source_url = product_url
                if not img_urls:
                    raise ValidationError(
                        _("SICK product image not found in API response.")
                    )

                img_url = img_urls[0]
                print("image_url",img_url)
                description = ""

                tarea_key = next(
                    (k for k in master_values.keys() if k.startswith("Tarea")),
                    None
                )

                if tarea_key:
                    tareas = master_values.get(tarea_key, [])
                    description = ", ".join(tareas)
                    record.description_ecommerce = description
                    _logger.info("Description set for product %s: %s", record.name, description[:100] + "...")
                else:
                    _logger.warning("No description found for product %s", record.name)

                # Download image using same proxy
                record._download_and_set_image(img_url, proxy_used)
                record._post_sync_message('SICK')

            except ValidationError:
                raise

            except Exception:
                _logger.exception(
                    "Unexpected error while scraping SICK product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping SICK product."
                ))

    def get_banner_data_from_shop(self):
        for record in self:
            proxies = self.get_proxies()
            try:
                record._check_brand('BANNER ENGINEERING')

                url = record.get_brand_url()
                if not url:
                    raise ValidationError(_("No valid URL found."))
                record.source_url = url

                headers = {
                    'User-Agent': random.choice(self.get_user_agents())
                }
                # Use proxy if available, else fallback to direct request
                if proxies:
                    response, proxy_used = record.make_request(
                        url, headers, proxies, self.get_user_agents()
                    )
                else:
                    _logger.info("No proxies configured. Using server IP.")
                    response = requests.get(
                        url,
                        headers=record._get_headers(),
                        timeout=30
                    )
                    proxy_used = None

                _logger.info(
                    "Response for product %s: %s",
                    record.name, response
                )

                if not response or response.status_code != 200:
                    raise ValidationError(_("Failed to fetch Banner page."))

                soup = BeautifulSoup(response.text, 'html.parser')

                img = soup.select_one(
                    "div.bnr-featuredimage div.featuredimage-hero.js-hero-img.has-border picture img")
                main_description = soup.select_one('div.main-info-col div.main-description')
                if not img:
                    raise ValidationError(_("Banner product image not found."))

                img_url = img.get("srcset")
                if not img_url:
                    raise ValidationError(_("Image src missing."))

                img_url = "https://www.bannerengineering.com" + img_url
                record._download_and_set_image(img_url, proxy_used)
                if main_description:
                    record.description_ecommerce = main_description.decode_contents().strip()
                record._post_sync_message('BANNER ENGINEERING')
                # Let Odoo show validation errors
            except ValidationError:
                raise

            # Log unexpected errors properly
            except Exception as e:
                _logger.exception(
                    "Unexpected error while scraping BANNER ENGINEERING product %s",
                    record.name
                )
                raise ValidationError(_(
                    "Unexpected error occurred while scraping BANNER ENGINEERING product: %s"
                ) % str(e))

    def get_festo_data_from_shop(self):
        for record in self:
            record._check_brand('FESTO')
            code = self.replace_space_with_percent(record.default_code)

            url = record.get_brand_url()
            if not url:
                raise ValidationError(_("No valid URL found."))
            record.source_url = url

            proxies = self.get_proxies()
            user_agents = self.get_user_agents()

            session = requests.Session()

            headers = {
                'User-Agent': random.choice(user_agents),
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
                'Accept-Language': 'es-MX,es;q=0.8,en-US;q=0.5,en;q=0.3',
                'Accept-Encoding': 'gzip, deflate',
                'Connection': 'keep-alive',
                'Upgrade-Insecure-Requests': '1',
                'Sec-Fetch-Dest': 'document',
                'Sec-Fetch-Mode': 'navigate',
                'Sec-Fetch-Site': 'none',
                'Sec-Fetch-User': '?1',
            }

            session.headers.update(headers)
            session.headers.update({'Referer': 'https://www.festo.com/mx/es/'})

            proxy_used = None
            response = None
            proxies_dict = None

            # ---------- Proxy rotation logic ----------
            max_attempts = 5
            attempts = 0

            if not proxies:
                _logger.info("No proxies configured. Using server IP.")
                time.sleep(random.uniform(1, 2))
                response = session.get(url, timeout=30, )
            else:
                while attempts < max_attempts and proxies:
                    attempts += 1

                    proxy = proxies.pop(0)
                    proxies.append(proxy)
                    proxy_used = proxy

                    ip, port = proxy.split(':')
                    proxies_dict = {
                        'http': f'http://{ip}:{port}',
                        'https': f'http://{ip}:{port}',
                    }

                    _logger.info(
                        "Festo request using proxy %s (attempt %s/%s)",
                        ip, attempts, max_attempts
                    )

                    time.sleep(random.uniform(1, 2))

                    try:
                        response = session.get(
                            url,
                            timeout=30,
                            proxies=proxies_dict
                        )

                        if response.status_code == 200:
                            break

                        _logger.info(
                            "Proxy %s failed with status %s",
                            ip,
                            response.status_code
                        )

                    except requests.exceptions.RequestException as e:
                        _logger.info("Proxy %s failed: %s", ip, e)

            # ---------- 403 mobile fallback ----------
            if response and response.status_code == 403:
                _logger.debug("403 detected. Retrying with Mobile User-Agent...")

                session = requests.Session()
                headers_mobile = {
                    'User-Agent': 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
                    'Accept-Language': 'es-MX,es;q=0.9,en-US;q=0.8,en;q=0.7',
                    'Accept-Encoding': 'gzip, deflate',
                }
                session.headers.update(headers_mobile)

                try:
                    session.get(
                        "https://www.festo.com/mx/es/",
                        timeout=20,
                        proxies=proxies_dict if proxies else None
                    )
                except Exception:
                    pass

                response = session.get(
                    url,
                    timeout=30,
                    proxies=proxies_dict if proxies else None
                )

            if not response or response.status_code != 200:
                raise ValidationError(
                    _("Failed to fetch FESTO page. Status: %s") %
                    (response.status_code if response else "No Response")
                )

            soup = BeautifulSoup(response.text, 'html.parser')

            # ---------- Image extraction ----------
            img_url = None
            widgets = soup.find_all("div", class_="jsx-reco-widget")

            for widget in widgets:
                data_article_str = widget.get("data-article")
                if data_article_str:
                    try:
                        data_article = json.loads(data_article_str)
                        part_number = data_article.get("partNumber")
                        if str(part_number).strip() == str(code).strip():
                            img_url = data_article.get("pictureUrl")
                            if img_url:
                                break
                    except json.JSONDecodeError:
                        continue
            if not img_url:
                og_image = soup.find("meta", property="og:image")
                if og_image:
                    img_url = og_image.get("content")

            if not img_url:
                img_tag = soup.select_one(
                    ".product-detail-image-gallery__image img"
                )
                if img_tag:
                    img_url = img_tag.get("src") or img_tag.get("data-src")

            if img_url:
                if not img_url.startswith("http"):
                    img_url = "https://www.festo.com" + img_url

                _logger.debug("Found image: %s", img_url)
                record._download_and_set_image_festo(img_url, proxy_used)
            else:
                _logger.debug("No image found in Festo page")
                raise ValidationError(_("Festo product image not found."))

            # ---------- Technical description ----------
            tech_div = soup.select_one(
                "div.jsx-technical-data-table.js-technical-data"
            )

            if tech_div and tech_div.get("data-features"):
                try:
                    features_data = json.loads(tech_div["data-features"])
                    features = features_data.get("features", [])

                    rows = []
                    for feat in features:
                        name = feat.get("name", "")
                        values = [
                            v.get("value", "")
                            for v in feat.get("featureValues", [])
                            if v.get("value")
                        ]

                        if name and values:
                            rows.append(
                                f"<tr><td><b>{name}</b></td>"
                                f"<td>{', '.join(values)}</td></tr>"
                            )

                    if rows:
                        description_html = (
                                "<table class='table table-sm'>"
                                + "".join(rows) +
                                "</table>"
                        )

                        record.description_ecommerce = description_html
                        record._post_sync_message('FESTO')

                        _logger.info(
                            "Festo technical description extracted for %s",
                            record.name
                        )

                except Exception as e:
                    _logger.warning("Failed parsing FESTO features: %s", e)

    def _download_and_set_image_festo(self, img_url, proxy_used=None):
        session = requests.Session()

        # Use headers similar to the successful page request
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0',
            'Accept': 'image/avif,image/webp,*/*',
            'Accept-Language': 'es-MX,es;q=0.8,en-US;q=0.5,en;q=0.3',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
            'Referer': 'https://www.festo.com/mx/es/',
            'Sec-Fetch-Dest': 'image',
            'Sec-Fetch-Mode': 'no-cors',
            'Sec-Fetch-Site': 'same-origin',
        }

        session.headers.update(headers)

        proxies_dict = None

        # ---- Added proxy support ----
        if proxy_used:
            ip, port = proxy_used.split(':')
            proxies_dict = {
                'http': f'http://{ip}:{port}',
                'https': f'http://{ip}:{port}',
            }
        # -----------------------------

        try:
            response = session.get(
                img_url,
                timeout=30,
                proxies=proxies_dict
            )
        except Exception as e:
            raise ValidationError(_("Failed to download Festo image: %s") % str(e))

        if response.status_code != 200:
            raise ValidationError(
                _("Failed to download Festo product image. Status: %s")
                % response.status_code
            )

        self.image_1920 = base64.b64encode(response.content)
        self.image_url = img_url
        self._record_scrapping_date()
