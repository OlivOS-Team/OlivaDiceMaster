# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   webTool.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   OOPM 的 HTTPS 更新源、版本检测与插件包校验
"""

import json
import os
import tempfile
import zipfile
import zlib
from contextlib import contextmanager
from urllib.parse import urljoin

import requests

import OlivaDiceMaster


class UpdateError(Exception):
    """可以直接显示给骰主的错误，不包含请求地址或底层异常文本。"""


class SourceUnavailable(UpdateError):
    """源站暂不可用，可以尝试同一版本的其他 HTTPS 来源。"""


@contextmanager
def _response(url, *, params=None):
    # 保留 Requests 的代理、NO_PROXY 和管理员指定的 CA；移除明文适配器，覆盖重定向的每一跳。
    with requests.Session() as session:
        del session.adapters['http://']
        session.headers['User-Agent'] = 'OlivaDiceMaster/%s' % OlivaDiceMaster.data.OlivaDiceMaster_ver_short
        try:
            if not isinstance(url, str) or not url.lower().startswith('https://'):
                raise UpdateError('更新源只允许 HTTPS')
            # 带 bot hash 的版本探测不跟随重定向，也不参与镜像回退。
            try:
                res = session.get(url, params=params, allow_redirects=params is None, timeout=(8, 60), stream=True)
            except requests.RequestException:
                raise
            except OSError:
                raise UpdateError('TLS 配置错误：本地证书文件不可用') from None
            except ValueError:
                raise UpdateError('请求地址或重定向地址格式错误') from None
            with res:
                if res.status_code != 200:
                    raise SourceUnavailable('HTTP %s' % res.status_code)
                yield res
        except requests.exceptions.SSLError:
            raise SourceUnavailable('TLS 证书或握手验证失败') from None
        except (requests.exceptions.InvalidSchema, requests.exceptions.InvalidURL, requests.exceptions.MissingSchema):
            raise UpdateError('地址格式错误或重定向目标不是 HTTPS') from None
        except requests.exceptions.TooManyRedirects:
            raise SourceUnavailable('HTTP 重定向过多') from None
        except requests.RequestException:
            raise SourceUnavailable('网络连接或传输失败，请检查网络和代理') from None


def _json(res):
    try:
        value = res.json()
    except ValueError:
        raise UpdateError('响应格式错误：不是有效的 JSON') from None
    if not isinstance(value, dict):
        raise UpdateError('响应格式错误：应为 JSON 对象')
    return value


def checkout_svn(bot_hash, version):
    with _response('https://api.oliva.icu/checkout/', params={'hash': bot_hash, 'version': version}) as res:
        value = _json(res)
    if value.get('code') != 0:
        raise UpdateError('版本检测接口未返回成功状态')
    data = value.get('data')
    if not isinstance(data, dict) or type(data.get('svn')) is not int:
        raise UpdateError('版本检测响应格式错误：缺少有效的 svn')
    return data['svn']


def _read_index(url):
    with _response(url) as res:
        models = _json(res).get('model')
        if not isinstance(models, dict):
            raise UpdateError('索引格式错误：缺少 model 对象')
        for model in models.values():
            if not isinstance(model, dict) or not isinstance(model.get('main'), dict):
                raise UpdateError('索引格式错误：缺少 main 对象')
            command = model['main'].get('command')
            if command is not None and (
                not isinstance(command, str) or not command or command in ('.', '..')
                or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in command)
            ):
                raise UpdateError('索引格式错误：无效的插件名')
            for key in ('main', 'github'):
                info = model.get(key)
                if not isinstance(info, dict) or 'opk_path' not in info:
                    continue
                path = info['opk_path']
                if not isinstance(path, str) or not path.strip():
                    raise UpdateError('索引格式错误：无效的 opk_path')
                try:
                    info['opk_path'] = urljoin(res.url, path)
                except ValueError:
                    raise UpdateError('索引格式错误：无效的 opk_path') from None
        return models


def get_index():
    primary = OlivaDiceMaster.data.OlivaDiceMaster_oopm_host
    try:
        return _read_index(primary)
    except SourceUnavailable as first:
        if primary != OlivaDiceMaster.data.OOPM_DEFAULT_INDEX:
            raise
        try:
            return _read_index(OlivaDiceMaster.data.OOPM_BACKUP_INDEX)
        except UpdateError as second:
            raise UpdateError('主索引：%s；备用索引：%s' % (first, second)) from None


def _check_opk(path, name, info):
    try:
        with zipfile.ZipFile(path) as archive:
            if not {'__init__.py', 'main.py', 'app.json'}.issubset(archive.namelist()):
                raise UpdateError('OPK 格式错误：缺少插件入口或清单')
            manifest = json.loads(archive.read('app.json').decode('utf-8'))
            if not isinstance(manifest, dict) or manifest.get('namespace') != name:
                raise UpdateError('OPK 清单中的插件名与索引不符')
            if any(str(manifest.get(key)) != str(info[key]) for key in ('version', 'svn') if key in info):
                raise UpdateError('OPK 清单版本与索引不符')
            if archive.testzip() is not None:
                raise UpdateError('OPK 数据校验失败')
    except (zipfile.BadZipFile, ValueError, RuntimeError, EOFError, zlib.error):
        raise UpdateError('OPK 格式错误：压缩包或清单损坏') from None


def _download(url, path, name, info):
    # 与目标位于同一目录，下载、校验或最终替换失败时均保留旧包。
    temp = None
    try:
        with _response(url) as res:
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(os.path.abspath(path)), delete=False) as handle:
                temp = handle.name
                for chunk in res.iter_content(65536):
                    handle.write(chunk)
        _check_opk(temp, name, info)
        os.replace(temp, path)
        temp = None
    finally:
        if temp is not None:
            os.unlink(temp)


def install_opk(model, name, path):
    info = model['main']
    url = info.get('opk_path')
    if not url:
        raise UpdateError('索引格式错误：缺少 opk_path')
    # 官方旧索引的 main 仍写作 HTTP，只升级已知镜像前缀，不会通过 HTTP 探测。
    if url.startswith('http://api.dice.center/OlivaDiceVer/'):
        url = 'https:' + url[len('http:'):]
    try:
        try:
            _download(url, path, name, info)
        except SourceUnavailable as first:
            backup = model.get('github')
            if not isinstance(backup, dict) or not all(
                key in info and backup.get(key) == info[key] for key in ('command', 'version', 'svn')
            ):
                raise
            backup_url = backup.get('opk_path')
            if not backup_url or backup_url == url:
                raise
            try:
                _download(backup_url, path, name, info)
            except UpdateError as second:
                raise UpdateError('主下载源：%s；备用下载源：%s' % (first, second)) from None
    except OSError:
        raise UpdateError('本地文件写入或替换失败，请检查空间和插件目录权限') from None
