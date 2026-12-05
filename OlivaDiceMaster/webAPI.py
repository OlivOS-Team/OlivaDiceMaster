# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   webAPI.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivaDiceCore
import OlivaDiceMaster

import threading
import time


def init_getCheckAPI(botDict: dict):
    threading.Thread(target=getCheckAPI, args=(botDict,)).start()


def getCheckAPI(botDict: dict):
    while True:
        try:
            # 任一账号关闭自动更新时，不能重载共享实例，也无需发送账号标识。
            if botDict and all(
                OlivaDiceCore.console.getConsoleSwitchByHash('masterAutoUpdate', bot) == 1 for bot in botDict
            ):
                svn = None
                for bot in botDict:
                    try:
                        result = OlivaDiceMaster.webTool.checkout_svn(bot, OlivaDiceCore.data.OlivaDiceCore_ver_short)
                    except OlivaDiceMaster.webTool.UpdateError as exc:
                        if OlivaDiceMaster.data.globalProc is not None:
                            OlivaDiceMaster.data.globalProc.log(
                                3, '访问版本检测接口失败：%s' % exc,
                                [('OlivaDice', 'default'), ('autoupdate', 'default')],
                            )
                        continue
                    svn = result if svn is None else max(result, svn)
                if svn is not None and svn > OlivaDiceCore.data.OlivaDiceCore_svn:
                    if OlivaDiceMaster.data.globalProc is not None:
                        OlivaDiceMaster.data.globalProc.log(
                            3,
                            '检测到新版本: %s, 即将自动更新' % svn,
                            [('OlivaDice', 'default'), ('autoupdate', 'default')],
                        )
                        replyMsg = OlivaDiceCore.msgReply.replyMsg
                        isMatchWordStart = OlivaDiceCore.msgReply.isMatchWordStart
                        getMatchWordStartRight = OlivaDiceCore.msgReply.getMatchWordStartRight
                        skipSpaceStart = OlivaDiceCore.msgReply.skipSpaceStart
                        OlivaDiceMaster.msgReplyModel.replyOOPM_ShowUpdate_command(
                            plugin_event=None,
                            Proc=OlivaDiceMaster.data.globalProc,
                            tmp_reast_str='update',
                            dictStrCustom={},
                            dictTValue={},
                            skipSpaceStart=skipSpaceStart,
                            getMatchWordStartRight=getMatchWordStartRight,
                            isMatchWordStart=isMatchWordStart,
                            replyMsg=replyMsg,
                            flagReply=False,
                        )
                elif svn is not None:
                    if OlivaDiceMaster.data.globalProc is not None:
                        OlivaDiceMaster.data.globalProc.log(
                            2, '当前已为最新版本', [('OlivaDice', 'default'), ('autoupdate', 'default')]
                        )
        except Exception:
            if OlivaDiceMaster.data.globalProc is not None:
                OlivaDiceMaster.data.globalProc.log(
                    3,
                    '发生了未曾设想的错误! 但不会影响正常运行~',
                    [('OlivaDice', 'default'), ('autoupdate', 'default')],
                )
        time.sleep(1 * 60 * 60)
