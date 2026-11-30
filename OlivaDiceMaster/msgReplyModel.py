# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   msgReplyModel.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivaDiceCore
import OlivaDiceMaster

import os
import re
import time


def find_plugin_path_recursive(base_path, namespace, max_depth=10):
    """
    递归查找插件的实际路径
    """

    def search_recursive(current_path, current_depth):
        if current_depth > max_depth:
            return (None, None)
        try:
            items = os.listdir(current_path)
        except Exception:
            return (None, None)
        opk_file = namespace + '.opk'
        if opk_file in items:
            return ('opk', os.path.join(current_path, opk_file))
        if namespace in items:
            src_path = os.path.join(current_path, namespace)
            if os.path.isdir(src_path):
                app_json = os.path.join(src_path, 'app.json')
                if os.path.exists(app_json):
                    return ('src', src_path)
        for item in items:
            if item.startswith('.'):
                continue
            item_path = os.path.join(current_path, item)
            if os.path.isdir(item_path):
                result = search_recursive(item_path, current_depth + 1)
                if result[0] is not None:
                    return result
        return (None, None)

    return search_recursive(base_path, 0)


def getOopmRemoteVersion(api_model, name, branch='main'):
    # 更新源里有 version+svn 才算拿到最新版本
    if type(api_model) is not dict or not isinstance(name, str):
        return None
    model_data = api_model.get(name)
    if type(model_data) is not dict:
        for item in api_model.values():
            if type(item) is not dict:
                continue
            info = item.get(branch)
            if type(info) is dict and str(info.get('command', '')).lower() == name.lower():
                model_data = item
                break
        else:
            return None
    info = model_data.get(branch)
    if type(info) is not dict:
        return None
    version = info.get('version')
    svn = info.get('svn')
    if version is None or svn is None:
        return None
    return '%s(%s)' % (version, svn)


def _version_mark(local_ver, remote_ver):
    if not remote_ver:
        return '=×'
    if local_ver == remote_ver:
        return '=='
    local = re.search(r'\(([0-9]+)\)$', str(local_ver))
    remote = re.search(r'\(([0-9]+)\)$', str(remote_ver))
    if local and remote and int(remote[1]) < int(local[1]):
        return '[本地较新]=×'
    return '=>'


def formatOopmListLine(name, local_ver, remote_ver):
    if remote_ver:
        mark = _version_mark(local_ver, remote_ver)
        return '[%s] - %s %s %s' % (name, local_ver, mark, remote_ver)
    return '[%s] - %s' % (name, local_ver)


def replyOOPM_ShowUpdate_command(
    plugin_event,
    Proc,
    tmp_reast_str,
    dictStrCustom,
    dictTValue,
    skipSpaceStart,
    getMatchWordStartRight,
    isMatchWordStart,
    replyMsg,
    flagReply=True,
):
    flag_type = None
    if isMatchWordStart(tmp_reast_str, 'show'):
        tmp_reast_str = getMatchWordStartRight(tmp_reast_str, 'show')
        tmp_reast_str = skipSpaceStart(tmp_reast_str)
        tmp_reast_str = tmp_reast_str.rstrip(' ')
        flag_type = 'show'
    elif isMatchWordStart(tmp_reast_str, 'update'):
        tmp_reast_str = getMatchWordStartRight(tmp_reast_str, 'update')
        tmp_reast_str = skipSpaceStart(tmp_reast_str)
        tmp_reast_str = tmp_reast_str.rstrip(' ')
        flag_type = 'update'
    tmp_reply_str_1 = ''
    tmp_reply_str_1_list = []
    tmp_model_branch_select = 'main'
    if tmp_reast_str == '':
        tmp_omodel_select = 'all'
    else:
        tmp_omodel_select = tmp_reast_str
    index_error = None
    try:
        tmp_api_data_model = OlivaDiceMaster.webTool.get_index()
    except OlivaDiceMaster.webTool.UpdateError as exc:
        tmp_api_data_model = None
        index_error = str(exc)
    tmp_omodel_list = OlivaDiceCore.crossHook.dictHookList['model']
    tmp_omodel_list_select = []
    for tmp_omodel_list_this in tmp_omodel_list:
        if tmp_omodel_select.lower() in [tmp_omodel_list_this[0].lower(), 'all']:
            tmp_omodel_list_select.append(tmp_omodel_list_this)
    if flag_type == 'show' and len(tmp_omodel_list_select) > 0:
        for tmp_omodel_list_this in tmp_omodel_list_select:
            remote_ver = getOopmRemoteVersion(tmp_api_data_model, tmp_omodel_list_this[0], tmp_model_branch_select)
            tmp_omodel_ver_target = remote_ver or 'N/A'
            tmp_omodel_ver_compare = _version_mark(tmp_omodel_list_this[1], remote_ver)
            plugin_exist_type, plugin_path = find_plugin_path_recursive(
                OlivaDiceMaster.data.pluginAppDir, tmp_omodel_list_this[0]
            )
            if plugin_exist_type == 'src':
                tmp_omodel_ver_compare = '[SRC]=×'
            elif plugin_exist_type is None:
                tmp_omodel_ver_compare = '[DEV]=×'
            tmp_reply_str_1_list.append(
                '[%s]\n%s %s %s'
                % (tmp_omodel_list_this[0], tmp_omodel_list_this[1], tmp_omodel_ver_compare, tmp_omodel_ver_target)
            )
        tmp_reply_str_1 = '\n'.join(tmp_reply_str_1_list)
        if index_error:
            tmp_reply_str_1 += '\n更新源访问失败：' + index_error
        dictTValue['tMasterResult'] = tmp_reply_str_1
        if flagReply:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strMasterReply'], dictTValue
            )
            replyMsg(plugin_event, tmp_reply_str)
    elif not index_error and flag_type == 'update' and len(tmp_omodel_list_select) > 0:
        flag_done = True
        flag_need_done = False
        update_plan_list = []
        blocked_update_list = []
        # 先检查全部选中的模块；任何源码或开发模式插件都会阻止本批次更新。
        for entry in tmp_omodel_list_select:
            name, local_ver = entry[:2]
            kind, path = find_plugin_path_recursive(OlivaDiceMaster.data.pluginAppDir, name)
            if kind != 'opk':
                blocked_update_list.append(name)
                continue
            model = tmp_api_data_model.get(name)
            if model is None:
                continue
            remote_ver = getOopmRemoteVersion(tmp_api_data_model, name, tmp_model_branch_select)
            if _version_mark(local_ver, remote_ver) != '=>':
                continue
            update_plan_list.append({
                'name': name,
                'model': model,
                'target_path': path,
                'tMasterOopkNameList': '[%s]\n%s => %s' % (name, local_ver, remote_ver),
            })
        if blocked_update_list:
            if flagReply:
                dictTValue['tMasterResult'] = '检测到SRC/DEV模式模块[%s]，已取消更新。' % ','.join(
                    blocked_update_list
                )
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strMasterReply'], dictTValue
                )
                replyMsg(plugin_event, tmp_reply_str)
            else:
                if OlivaDiceMaster.data.globalProc is not None:
                    OlivaDiceMaster.data.globalProc.log(
                        2,
                        '检测到SRC/DEV模式模块[%s]，停止自动更新。' % ','.join(blocked_update_list),
                        [('OlivaDice', 'default'), ('autoupdate', 'default')],
                    )
            return
        # 逐个更新
        for update_plan in update_plan_list:
            dictTValue['tMasterOopkNameList'] = update_plan['tMasterOopkNameList']
            try:
                OlivaDiceMaster.webTool.install_opk(
                    update_plan['model'], update_plan['name'], update_plan['target_path']
                )
            except OlivaDiceMaster.webTool.UpdateError as exc:
                if flagReply:
                    msg = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strMasterOopmDownloadFailed'], dictTValue
                    )
                    replyMsg(plugin_event, '%s：%s' % (msg, exc))
                else:
                    OlivaDiceMaster.data.globalProc.log(
                        3, '模块下载失败：%s' % exc, [('OlivaDice', 'default'), ('autoupdate', 'default')]
                    )
                flag_done = False
                break
            if flagReply:
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strMasterOopmUpdate'], dictTValue
                )
                replyMsg(plugin_event, tmp_reply_str)
            else:
                OlivaDiceMaster.data.globalProc.log(
                    2, dictTValue['tMasterOopkNameList'], [('OlivaDice', 'default'), ('autoupdate', 'default')]
                )
            flag_need_done = True
        if flag_done and flag_need_done:
            if flagReply:
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strMasterOopmUpdateAllDone'], dictTValue
                )
                replyMsg(plugin_event, tmp_reply_str)
            else:
                OlivaDiceMaster.data.globalProc.log(
                    2, '已全部更新成功，即将重载', [('OlivaDice', 'default'), ('autoupdate', 'default')]
                )
            time.sleep(1)
            Proc.set_restart()
        elif flag_done and not flag_need_done:
            if flagReply:
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strMasterOopmUpdateNotNeed'], dictTValue
                )
                replyMsg(plugin_event, tmp_reply_str)
            else:
                OlivaDiceMaster.data.globalProc.log(
                    2, '已检测完毕，无需更新', [('OlivaDice', 'default'), ('autoupdate', 'default')]
                )
    elif not index_error or flag_type == 'show':
        if flagReply:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strMasterOopmNotMatch'], dictTValue
            )
            replyMsg(plugin_event, tmp_reply_str)
        else:
            OlivaDiceMaster.data.globalProc.log(
                3, '更新失败: 未找到匹配模块', [('OlivaDice', 'default'), ('autoupdate', 'default')]
            )
    else:
        if flagReply:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strMasterOopmApiFailed'], dictTValue
            )
            replyMsg(plugin_event, '%s：%s' % (tmp_reply_str, index_error))
        else:
            OlivaDiceMaster.data.globalProc.log(
                3, '更新源访问失败：%s' % index_error, [('OlivaDice', 'default'), ('autoupdate', 'default')]
            )
