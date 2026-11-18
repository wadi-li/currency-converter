# -*- coding: utf-8 -*-
"""Точка входа Android: тот же сервер, что и в настольной версии, но HTTP-запросы
к источникам курсов выполняет Android (системные сертификаты, прокси, VPN)."""
import json

from java import jclass

import app
import sources

_Net = jclass("io.github.wadili.currency.Net")


def _http_get(url, xhr=False, accept=None):
    headers = {"User-Agent": sources.UA, "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"}
    if xhr:
        headers["X-Requested-With"] = "XMLHttpRequest"
    if accept:
        headers["Accept"] = accept
    return str(_Net.get(url, json.dumps(headers), int(sources.TIMEOUT * 1000)))


sources.http_get = _http_get


def start(db_path, index_html):
    return app.start_background(db_path=db_path, index_html=index_html)
