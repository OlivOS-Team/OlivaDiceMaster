# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   accountManager.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   多账号连接管理模块
"""

import json
import logging
import os
import re
import shutil
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager

import OlivaDiceCore
import OlivOS

import OlivaDiceMaster
from . import backup


def get_bot_display_name(botHash, bot_info, plugin_event=None):
    """
    获取bot的显示名称
    """
    bot_name = '未知'
    # 优先通过API调用获取名称
    try:
        # 如果plugin_event为None，或者plugin_event的bot_info与目标botHash不匹配，构建fake_event
        # 这样可以确保获取的是正确账号的名称
        if plugin_event is None or (hasattr(plugin_event, 'bot_info') and plugin_event.bot_info.hash != botHash):
            fake_event = OlivOS.API.Event(
                OlivOS.contentAPI.fake_sdk_event(bot_info=bot_info, fakename='OlivaDiceMaster'), None
            )
            res_data = fake_event.get_login_info(bot_info)
        else:
            res_data = plugin_event.get_login_info(bot_info)

        if res_data and res_data.get('active') and 'data' in res_data:
            bot_name = res_data['data'].get('name', '未知')
            if bot_name and bot_name != '未知':
                return bot_name
    except Exception:
        pass
    # 尝试从用户配置中获取保存的昵称
    try:
        if hasattr(bot_info, 'id') and hasattr(bot_info, 'platform') and bot_info.platform:
            bot_id = str(bot_info.id)
            bot_user_hash = OlivaDiceCore.userConfig.getUserHash(
                userId=bot_id, userType='user', platform=bot_info.platform['platform']
            )
            saved_name = OlivaDiceCore.userConfig.getUserConfigByKeyWithHash(
                userHash=bot_user_hash, userConfigKey='userName', botHash=botHash
            )
            if saved_name and saved_name != '用户':
                bot_name = saved_name
    except Exception:
        pass
    return bot_name


def get_bot_display_names(bot_info_dict, bot_hashes=None, plugin_event=None):
    """并发获取账号昵称，同一批次内每个账号只请求一次。"""
    if bot_hashes is None:
        bot_hashes = list(bot_info_dict)
    else:
        bot_hashes = [bot_hash for bot_hash in dict.fromkeys(bot_hashes) if bot_hash in bot_info_dict]
    if not bot_hashes:
        return {}

    def fetch_name(bot_hash):
        try:
            return bot_hash, get_bot_display_name(bot_hash, bot_info_dict[bot_hash], plugin_event)
        except Exception:
            return bot_hash, '未知'

    max_workers = min(32, len(bot_hashes))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        return dict(executor.map(fetch_name, bot_hashes))


def checkCircularDependency(slaveBotHash, masterBotHash, relations):
    """
    检查是否存在循环依赖
    """
    if slaveBotHash == masterBotHash:
        return True, '从账号和主账号不能相同'

    # 辅助函数：查找某个账号的主账号
    def find_master(bot_hash):
        for master, slaves in relations.items():
            if bot_hash in slaves:
                return master
        return None

    # 从 masterBotHash 向上查找，看是否会在链中遇到 slaveBotHash
    visited = set()
    queue = [masterBotHash]
    while queue:
        current = queue.pop(0)
        if current == slaveBotHash:
            return True, '检测到循环依赖：主账号已经在从账号的关系链中'
        if current in visited:
            continue
        visited.add(current)
        # 获取 current 的主账号
        master = find_master(current)
        if master:
            queue.append(master)
    # 从 slaveBotHash 向上查找，看是否会在链中遇到 masterBotHash
    visited2 = set()
    queue2 = [slaveBotHash]
    while queue2:
        current = queue2.pop(0)
        if current == masterBotHash:
            return True, '检测到循环依赖：从账号已经在主账号的关系链中'
        if current in visited2:
            continue
        visited2.add(current)
        # 获取 current 的主账号
        master = find_master(current)
        if master:
            queue2.append(master)
    # 检查 slaveBotHash 的所有从账号，看它们是否会在链中回到 masterBotHash
    slaveBotHash_slaves = relations.get(slaveBotHash, [])
    for slave_of_slave in slaveBotHash_slaves:
        visited_slave = set()
        queue_slave = [slave_of_slave]
        while queue_slave:
            current_slave = queue_slave.pop(0)
            if current_slave == masterBotHash:
                return True, '检测到循环依赖：从账号的从账号已经在主账号的关系链中'
            if current_slave in visited_slave:
                continue
            visited_slave.add(current_slave)
            # 检查 current_slave 是否在 masterBotHash 的上级链中
            visited_master = set()
            queue_master = [masterBotHash]
            while queue_master:
                check_master = queue_master.pop(0)
                if check_master == current_slave:
                    return True, '检测到循环依赖：建立此关系后会形成循环'
                if check_master in visited_master:
                    break
                visited_master.add(check_master)
                # 获取 check_master 的主账号
                master = find_master(check_master)
                if master:
                    queue_master.append(master)
            # 继续查找 current_slave 的主账号
            master = find_master(current_slave)
            if master:
                queue_slave.append(master)
    return False, ''


@backup.lockedConfig()
def linkAccount(slaveBotHash, masterBotHash, bot_info_dict=None):
    """
    建立主从关系（为从账号添加一个主账号）
    """
    try:
        # 验证hash是否存在
        if bot_info_dict is not None:
            if slaveBotHash not in bot_info_dict:
                return False, f'从账号 {slaveBotHash} 不存在于当前进程的账号列表中'
            if masterBotHash not in bot_info_dict:
                return False, f'主账号 {masterBotHash} 不存在于当前进程的账号列表中'
        # 获取当前的关系配置
        relations = OlivaDiceCore.console.getAllAccountRelations()
        # 检查账号不能为unity
        # 无论是主账号还是从账号都不能为unity
        if slaveBotHash.lower() == 'unity':
            return False, '从账号不能为unity'
        if masterBotHash.lower() == 'unity':
            return False, '主账号不能为unity'
        # 检查 slaveBotHash 是否已经有主账号
        current_masters = OlivaDiceCore.console.getMasterBotHashList(slaveBotHash)
        if current_masters:
            if masterBotHash in current_masters:
                return False, f'账号 {slaveBotHash} 已经是 {masterBotHash} 的从账号'
            else:
                current_master = current_masters[0]
                return (
                    False,
                    f'账号 {slaveBotHash} 已经是 {current_master} 的从账号，一个从账号只能有一个主账号，请先断开现有关系',
                )
        # 检查 masterBotHash 是否已经是某个账号的从账号
        # 如果 masterBotHash 是从账号，则它不能作为主账号接受新的从账号
        master_masters = OlivaDiceCore.console.getMasterBotHashList(masterBotHash)
        if master_masters:
            master_master = master_masters[0]
            return False, f'账号 {masterBotHash} 已经是 {master_master} 的从账号，从账号不能作为主账号'
        # 检查循环依赖（保险起见）
        hasCircular, errorMsg = checkCircularDependency(slaveBotHash, masterBotHash, relations)
        if hasCircular:
            return False, errorMsg
        # 设置主从关系
        OlivaDiceCore.console.setAccountRelation(slaveBotHash, masterBotHash)
        OlivaDiceCore.console.saveAccountRelationConfig()
        return True, f'已建立主从关系: {slaveBotHash}(从) -> {masterBotHash}(主)'
    except Exception as e:
        return False, f'建立主从关系失败: {str(e)}'


@backup.lockedConfig()
def unlinkAccount(slaveBotHash, masterBotHash=None, bot_info_dict=None):
    """
    断开主从关系
    如果账号是主账号，断开所有以它为主账号的从账号关系
    如果账号是从账号，断开它与主账号的关系（从账号只会有一个主账号）
    """
    try:
        if bot_info_dict is not None:
            if slaveBotHash not in bot_info_dict:
                return False, f'账号 {slaveBotHash} 不存在于当前进程的账号列表中'

        # 检查是否是主账号（在relations中是key）
        relations = OlivaDiceCore.console.getAllAccountRelations()
        if slaveBotHash in relations:
            # 是主账号，断开所有从账号与它的关系
            slave_count = len(relations[slaveBotHash])
            for slave in tuple(relations[slaveBotHash]):
                OlivaDiceCore.console.removeAccountRelation(slave, slaveBotHash)
            OlivaDiceCore.console.saveAccountRelationConfig()
            return True, f'已断开主从关系: 主账号 {slaveBotHash} 与 {slave_count} 个从账号的关系已断开'

        # 检查是否是从账号（在某个主账号的value列表中）
        masterBotHash = OlivaDiceCore.console.getMasterBotHash(slaveBotHash)
        if masterBotHash:
            # 是从账号，断开与主账号的关系
            OlivaDiceCore.console.removeAccountRelation(slaveBotHash, masterBotHash)
            OlivaDiceCore.console.saveAccountRelationConfig()
            return True, f'已断开主从关系: {slaveBotHash}(从) ->/<- {masterBotHash}(主)'
        # 既不是主账号也不是从账号
        return False, f'账号 {slaveBotHash} 未建立主从关系'
    except Exception as e:
        return False, f'断开主从关系失败: {str(e)}'


def listAccountRelations(bot_info_dict, plugin_event=None):
    """
    列出所有账号和主从关系
    """
    try:
        relations = OlivaDiceCore.console.getAllAccountRelations()
        result_lines = []
        result_lines.append('=== 账号列表 ===')
        # relations 已经是 master_to_slaves 格式
        master_to_slaves = relations
        bot_names = get_bot_display_names(bot_info_dict, plugin_event=plugin_event)
        # 遍历所有账号
        for botHash in bot_info_dict:
            bot_name = bot_names.get(botHash, '未知')
            bot_id = bot_info_dict[botHash].id if hasattr(bot_info_dict[botHash], 'id') else '未知'
            # 检查账号角色
            masterHash = OlivaDiceCore.console.getMasterBotHash(botHash)
            if masterHash:
                # 从账号
                master_name = bot_names.get(masterHash, '未知')
                result_lines.append(f'[从账号] {bot_name}({bot_id})')
                result_lines.append(f'  Hash: {botHash}')
                result_lines.append(f'  主账号: {master_name} ({masterHash})')
            elif botHash in master_to_slaves:
                # 主账号
                result_lines.append(f'[主账号] {bot_name}({bot_id})')
                result_lines.append(f'  Hash: {botHash}')
                result_lines.append(f'  从账号数量: {len(master_to_slaves[botHash])}')
                for slave in master_to_slaves[botHash]:
                    slave_name = bot_names.get(slave, '未知')
                    result_lines.append(f'    - {slave_name} ({slave})')
            else:
                # 独立账号
                result_lines.append(f'[独立账号] {bot_name}({bot_id})')
                result_lines.append(f'  Hash: {botHash}')
            result_lines.append('')
        return '\n'.join(result_lines)
    except Exception as e:
        return f'列出账号关系失败: {str(e)}'


def showAccountInfo(botHash, bot_info_dict, plugin_event=None):
    """
    显示指定账号的详细信息
    """
    try:
        if botHash not in bot_info_dict:
            return f'未找到账号: {botHash}'
        bot_id = bot_info_dict[botHash].id if hasattr(bot_info_dict[botHash], 'id') else '未知'
        # 检查主从关系
        relations = OlivaDiceCore.console.getAllAccountRelations()
        masterHash = OlivaDiceCore.console.getMasterBotHash(botHash)
        slaves = relations.get(botHash, []) if not masterHash else []
        related_hashes = [botHash]
        if masterHash:
            related_hashes.append(masterHash)
        else:
            related_hashes.extend(slaves)
        bot_names = get_bot_display_names(bot_info_dict, related_hashes, plugin_event)
        bot_name = bot_names.get(botHash, '未知')
        result_lines = []
        result_lines.append('=== 账号信息 ===')
        result_lines.append(f'名称: {bot_name}')
        result_lines.append(f'ID: {bot_id}')
        result_lines.append(f'Hash: {botHash}')
        if masterHash:
            # 从账号
            result_lines.append('角色: 从账号')
            master_name = bot_names.get(masterHash, '未知')
            result_lines.append(f'主账号: {master_name} ({masterHash})')
            result_lines.append('数据重定向: 已启用')
        else:
            # 主账号或独立账号
            if slaves:
                result_lines.append('角色: 主账号')
                result_lines.append(f'从账号数量: {len(slaves)}')
                for slave in slaves:
                    slave_name = bot_names.get(slave, '未知')
                    result_lines.append(f'  - {slave_name} ({slave})')
            else:
                result_lines.append('角色: 独立账号')
                result_lines.append('主从关系: 未建立')
        return '\n'.join(result_lines)
    except Exception as e:
        return f'获取账号信息失败: {str(e)}'


def _accountPath(botHash):
    if not botHash or botHash != botHash.rstrip(' .') or any(char in botHash for char in '/\\:\0'):
        raise ValueError(f'无效账号 Hash: {botHash}')
    return os.path.join(OlivaDiceCore.data.dataDirRoot, botHash)


def _accountRecords(bot):
    users = OlivaDiceCore.userConfig
    records = getattr(users, 'iterAccountRecords', None)
    if callable(records):
        yield from records(bot)
        return
    # 旧版全量缓存可能含仅存在于其他账号目录的成员；另补入启动后新增的源文件。
    for key, record in users.dictUserConfigData.items():
        if not key.endswith('.tmp') and bot in record:
            yield key, record
    directory = os.path.join(_accountPath(bot), 'user')
    if os.path.exists(directory):
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.endswith('.tmp'):
                    continue
                record = _readRecord(entry.path)
                if entry.name not in users.dictUserConfigData and bot in record:
                    yield entry.name, record


def exportAccountData(sourceBotHash, Proc, export_path=None):
    """压缩包导出账号数据。"""
    try:
        source_dir = _accountPath(sourceBotHash)
        if export_path is None:
            export_path = OlivaDiceMaster.data.exportPath
            os.makedirs(export_path, exist_ok=True)
        if os.path.isdir(export_path):
            export_path = os.path.join(export_path, f'account_export_{sourceBotHash}.zip')
        with backup.dataSnapshot(account=True):
            directory = source_dir if os.path.exists(source_dir) else None
            if not backup.archiveData(directory, export_path, _accountRecords(sourceBotHash)):
                return False, f'源账号数据不存在: {sourceBotHash}'
        return True, f'账号数据已导出到: {os.fspath(export_path).replace(chr(92), "/")}'
    except Exception as e:
        return False, f'导出账号数据失败: {e}'


def _readRecord(path):
    with open(path, 'rb') as stream:
        try:
            record = json.load(stream)
        except ValueError as e:
            raise ValueError(f'无法读取 {path}: {e}') from e
    if not isinstance(record, dict):
        raise ValueError(f'{path} 的内容不是 JSON 对象')
    return record


def _extractAccount(zip_path, workspace):
    root = os.path.join(workspace, 'archive')
    with zipfile.ZipFile(zip_path) as archive:
        for item in archive.infolist():
            parts = item.filename.replace('\\', '/').split('/')
            if not any(part.endswith('.tmp') for part in parts):
                archive.extract(item, root)
    # 兼容直接导出的 ZIP 和多包一层账号目录的 ZIP，拒绝空包及误选的整库备份。
    account_dirs = {'user', 'console', 'extend', 'pcCard', 'censor'}
    if os.path.isdir(root):
        names = os.listdir(root)
        if len(names) == 1 and names[0] not in account_dirs:
            root = os.path.join(root, names[0])
    if not any(os.path.isdir(os.path.join(root, name)) for name in account_dirs):
        raise ValueError('压缩包中没有账号数据目录')
    return root


def _archiveRecords(user_dir, bot):
    if not os.path.exists(user_dir):
        return
    has_records = found = False
    with os.scandir(user_dir) as entries:
        for entry in entries:
            if entry.name.endswith('.tmp'):
                continue
            record = _readRecord(entry.path)
            has_records = True
            if bot in record:
                found = True
                yield entry.name, record
    if has_records and not found:
        raise ValueError(f'压缩包的用户记录中未找到源账号 {bot}，请核对源账号 Hash')


def _stageAccount(source_dir, sourceBotHash, targetBotHash, workspace, extracted):
    # 只读取源账号的用户成员。其他账号的副本以本地 Core 数据为准，不能从旧 ZIP 回灌。
    user_dir = os.path.join(source_dir, 'user')
    records = _archiveRecords(user_dir, sourceBotHash) if extracted else _accountRecords(sourceBotHash)
    incoming = {}
    for key, record in records:
        member = record[sourceBotHash]
        if not isinstance(member, dict) or not isinstance(member.get('configNote', {}), dict):
            raise ValueError(f'用户记录 {key} 的源账号 {sourceBotHash} 数据无效')
        if sourceBotHash != targetBotHash:
            member = _replaceHashInData(member, sourceBotHash, targetBotHash)
        incoming[key] = member

    if extracted:
        staged = source_dir
        if os.path.isdir(user_dir):
            os.replace(user_dir, os.path.join(workspace, 'source_users'))
    else:
        def exclude(directory, names):
            return [name for name in names if name.endswith('.tmp') or (directory == source_dir and name == 'user')]

        staged = os.path.join(workspace, 'incoming')
        if os.path.exists(source_dir):
            shutil.copytree(source_dir, staged, ignore=exclude, copy_function=shutil.copyfile)
        elif incoming:
            os.mkdir(staged)
        else:
            raise ValueError(f'源账号数据不存在: {sourceBotHash}')
    os.mkdir(os.path.join(staged, 'user'))
    switch = os.path.join(staged, 'console', 'switch.json')
    if os.path.exists(switch):
        _readRecord(switch)
    # 单卡加载会将坏 JSON 降级为空字典，懒加载甚至不会打开文件；切换目录前必须显式校验。
    for kind in ('data', 'selection', 'template', 'hiy', 'mh'):
        directory = os.path.join(staged, 'pcCard', kind)
        if os.path.exists(directory):
            with os.scandir(directory) as entries:
                for entry in entries:
                    _readRecord(entry.path)
    return staged, incoming


@contextmanager
def _legacyWriteUsers(changes, target, workspace, staged):
    """先在暂存区写目标用户；其他目录同步现存副本，直到目录与卡切换完成才提交。"""
    if not changes:
        yield
        return
    copies = {key: dict.fromkeys(record) for key, record in changes.items()}
    for bot in os.listdir(OlivaDiceCore.data.dataDirRoot):
        if bot == target:
            continue
        directory = os.path.join(_accountPath(bot), 'user')
        if os.path.isdir(directory):
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name in copies:
                        copies[entry.name][bot] = None

    write = getattr(OlivaDiceCore.userConfig, 'writeUserConfigDataAtomic', None)
    with ExitStack() as undo:
        for key, bots in copies.items():
            for bot in bots:
                path = os.path.join(staged if bot == target else _accountPath(bot), 'user', key)
                if bot != target:
                    if os.path.exists(path):
                        previous = os.path.join(workspace, 'copies', bot, key)
                        os.makedirs(os.path.dirname(previous), exist_ok=True)
                        shutil.copyfile(path, previous)
                        undo.callback(os.replace, previous, path)
                    else:
                        undo.callback(_removeIfCreated, path)
                if not changes[key]:
                    os.remove(path)
                elif write is not None:
                    write(path, changes[key])
                else:
                    # 3.4 系列仅有整条记录的非原子写入接口。
                    tmp = os.path.join(workspace, 'user.tmp')
                    with open(tmp, 'w', encoding='utf-8') as stream:
                        json.dump(changes[key], stream, ensure_ascii=False, indent=4)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    os.replace(tmp, path)
        yield
        undo.pop_all()


def _removeIfCreated(path):
    if os.path.exists(path):
        os.remove(path)


@contextmanager
def _legacyAccountImport(target, incoming, workspace, staged):
    users = OlivaDiceCore.userConfig.dictUserConfigData
    changes = {key: dict(record) for key, record in _accountRecords(target)}
    for record in changes.values():
        del record[target]
    for key, member in incoming.items():
        if key not in changes:
            changes[key] = dict(users.get(key, {}))
        changes[key][target] = member
    cards = OlivaDiceCore.pcCard
    stores = (
        cards.dictPcCardData,
        cards.dictPcCardSelection,
        cards.dictPcCardTemplate,
        cards.dictPcCardHiy,
        cards.dictPcCardMH,
    )
    with _legacyWriteUsers(changes, target, workspace, staged):
        yield
        previous = [store.get(target) for store in stores]
        try:
            for store in stores:
                store[target] = {}
            directory = os.path.join(_accountPath(target), 'pcCard', 'data')
            if os.path.isdir(directory):
                for key in os.listdir(directory):
                    cards.dataPcCardLoad(target, key)
        except BaseException:
            for store, original in zip(stores, previous):
                if original is None:
                    store.pop(target, None)
                else:
                    store[target] = original
            raise
    for key, record in changes.items():
        if record:
            users[key] = record
        else:
            users.pop(key, None)


def _performAccountDataImport(source, sourceBotHash, targetBotHash, Proc, from_zip=False):
    """新目录与旧目录分开准备，直到 Core 提交成功才释放旧目录。"""
    target = _accountPath(targetBotHash)
    export = OlivaDiceMaster.data.exportPath
    os.makedirs(export, exist_ok=True)
    workspace = tempfile.mkdtemp(dir=export)
    previous = os.path.join(workspace, 'previous')
    retain = False
    try:
        if from_zip:
            extracted = _extractAccount(source, workspace)
            staged, incoming = _stageAccount(extracted, sourceBotHash, targetBotHash, workspace, True)
        with backup.dataSnapshot(account=True):
            if not from_zip:
                staged, incoming = _stageAccount(source, sourceBotHash, targetBotHash, workspace, False)
            os.makedirs(OlivaDiceCore.data.dataDirRoot, exist_ok=True)
            existing = os.path.exists(target)
            backup_path = os.path.join(export, f'account_import_{targetBotHash}.zip')
            # 从上次自动备份恢复时，即使本次提交失败，也不能覆盖唯一的恢复源。
            if from_zip and os.path.exists(backup_path) and os.path.samefile(source, backup_path):
                backup_path = os.path.join(export, 'previous', os.path.basename(backup_path))
                os.makedirs(os.path.dirname(backup_path), exist_ok=True)
            if not backup.archiveData(target if existing else None, backup_path, _accountRecords(targetBotHash)):
                backup_path = None
            elif Proc:
                Proc.log(2, f'已备份目标账号数据到: {backup_path.replace(chr(92), "/")}')
            importer = getattr(getattr(OlivaDiceCore, 'dataWatch', None), 'accountImport', None)
            if callable(importer):
                transaction = importer(targetBotHash, incoming)
            else:
                transaction = _legacyAccountImport(targetBotHash, incoming, workspace, staged)
            installed = False
            try:
                with transaction:
                    if existing:
                        os.replace(target, previous)
                    os.replace(staged, target)
                    installed = True
            except BaseException as error:
                try:
                    if installed:
                        os.replace(target, staged)
                    if os.path.exists(previous):
                        os.replace(previous, target)
                except OSError as rollback_error:
                    retain = True
                    raise RuntimeError(f'{error}；恢复失败: {rollback_error}，已保留 {workspace}') from rollback_error
                copies = os.path.join(workspace, 'copies')
                if any(files for _, _, files in os.walk(copies)):
                    retain = True
                    raise RuntimeError(f'{error}；未恢复的用户副本已保留至 {copies}') from error
                raise
        return True, None, backup_path
    except Exception as e:
        return False, f'执行导入操作失败: {e}', None
    finally:
        if not retain:
            try:
                shutil.rmtree(workspace)
            except OSError:
                logging.exception('清理账号导入临时目录失败: %s', workspace)


def importAccountData(sourceBotHash, targetBotHash, Proc, overwrite=False):
    """
    从现有账号导入账号数据
    """
    try:
        # 检查账号不能为unity
        if sourceBotHash.lower() == 'unity':
            return False, '源账号不能为unity'
        if targetBotHash.lower() == 'unity':
            return False, '目标账号不能为unity'
        # 获取进程内的账号列表并验证
        bot_info_dict = getattr(Proc, 'Proc_data', {}).get('bot_info_dict')
        if bot_info_dict is not None:
            if sourceBotHash not in bot_info_dict:
                return False, f'源账号 {sourceBotHash} 不存在于当前进程的账号列表中'
            if targetBotHash not in bot_info_dict:
                return False, f'目标账号 {targetBotHash} 不存在于当前进程的账号列表中'
        if sourceBotHash == targetBotHash:
            return False, '源账号与目标账号不能相同'
        success, error_msg, backup_path = _performAccountDataImport(
            _accountPath(sourceBotHash), sourceBotHash, targetBotHash, Proc
        )
        if not success:
            return False, error_msg
        # 构建结果消息
        result_msg = f'账号数据已从 {sourceBotHash} 导入到 {targetBotHash}'
        if backup_path:
            result_msg += f'\n备份已保存到: {backup_path.replace(chr(92), "/")}'
        return True, result_msg
    except Exception as e:
        return False, f'导入账号数据失败: {str(e)}'


def importAccountDataFromZip(zip_path, targetBotHash, Proc, overwrite=False, sourceBotHash=None):
    """
    从压缩包导入账号数据
    """
    try:
        # 检查压缩包是否存在
        if not os.path.exists(zip_path):
            return False, f'压缩包不存在: {zip_path}', None
        # 尝试从文件名自动识别Hash
        auto_detected_hash = None
        filename = os.path.basename(zip_path)
        match = re.match(r'account_(?:export_|import_)?([a-f0-9]+)\.zip', filename, re.IGNORECASE)
        if match:
            auto_detected_hash = match.group(1)
        # 如果提供了sourceBotHash，使用提供的Hash；否则使用自动识别的Hash
        if sourceBotHash:
            detected_source_hash = sourceBotHash
        else:
            detected_source_hash = auto_detected_hash
        if not detected_source_hash:
            return False, '无法识别源账号Hash，请手动指定', auto_detected_hash
        if targetBotHash is None:
            if not auto_detected_hash:
                return False, '无法自动识别Hash，请手动指定目标账号Hash', auto_detected_hash
            targetBotHash = auto_detected_hash
        if detected_source_hash.lower() == 'unity':
            return False, '源账号不能为unity', auto_detected_hash
        if targetBotHash.lower() == 'unity':
            return False, '目标账号不能为unity', auto_detected_hash
        # 获取进程内的账号列表并验证
        bot_info_dict = getattr(Proc, 'Proc_data', {}).get('bot_info_dict')
        if bot_info_dict is not None:
            if targetBotHash not in bot_info_dict:
                return False, f'目标账号 {targetBotHash} 不存在于当前进程的账号列表中', auto_detected_hash
        success, error_msg, backup_path = _performAccountDataImport(
            zip_path, detected_source_hash, targetBotHash, Proc, from_zip=True
        )
        if not success:
            return False, error_msg, auto_detected_hash
        result_msg = f'账号数据已从压缩包导入到 {targetBotHash}\n源账号Hash: {detected_source_hash} -> 目标账号Hash: {targetBotHash}'
        if backup_path:
            result_msg += f'\n备份已保存到: {backup_path.replace(chr(92), "/")}'
        return True, result_msg, auto_detected_hash
    except Exception as e:
        return False, f'从压缩包导入账号数据失败: {e}', None


def _replaceHashInData(data, oldHash, newHash):
    """
    递归替换数据中的hash字符串
    """
    if isinstance(data, dict):
        result = {}
        for key, value in data.items():
            result[key] = _replaceHashInData(value, oldHash, newHash)
        return result
    elif isinstance(data, list):
        return [_replaceHashInData(item, oldHash, newHash) for item in data]
    elif isinstance(data, str):
        return data.replace(oldHash, newHash)
    else:
        return data
