"""内嵌家长端：直接复用 upstream 的家长管理界面，把它变成"模板编辑器"。

做法：把 parent-ui 的构建产物挂在 /admin/，再实现一套"虚拟设备"接口。
前端始终以为自己连着一台设备（它本来就是这么设计的：api.ts 里
buildApiUrl 对同源请求直接用相对路径），实际上 GET /api/state 返回的是
模板草稿，PUT /api/config 写回模板草稿，不碰任何真实设备。

关键点：不要 fork 前端。它靠 `location.pathname.startsWith('/admin')` 判断
自己被设备托管，然后从 localStorage 的 sotv-panel-sessions 里按 host 取 token
免登录 —— 我们只要在 index.html 里注入一段脚本把 token 塞进去即可。
"""
from __future__ import annotations

import io
import os
import shutil
import threading
import zipfile

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from . import config, db, template

# 运行时数据目录里的 admin（由用户上传自己的 StudyOnTV APK 解出，见 import_apk）
ADMIN_DIR = config.ADMIN_DIR
MAX_APK_BYTES = 300 * 1024 * 1024

_import_lock = threading.Lock()


class AdminImportError(Exception):
    pass


def has_admin() -> bool:
    return os.path.isfile(os.path.join(ADMIN_DIR, "index.html"))


def import_apk(data: bytes) -> dict:
    """从 StudyOnTV APK 里取出 assets/admin/ 整目录，原子替换到 ADMIN_DIR。

    APK 里的路径是 assets/admin/{index.html,assets/,icons/,manifest.webmanifest,sw.js}。
    不猜、不爬：zip 目录里有什么就是什么，和 APK 内置的家长界面逐字节一致。
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AdminImportError("不是有效的 APK / ZIP 文件") from exc
    names = zf.namelist()

    prefix = None
    for cand in ("assets/admin/", "admin/"):
        if cand + "index.html" in names:
            prefix = cand
            break
    if prefix is None:
        for n in names:
            if n.endswith("/admin/index.html"):
                prefix = n[: -len("index.html")]
                break
    if prefix is None or prefix + "index.html" not in names:
        raise AdminImportError("APK 里没有 admin/index.html（不是 StudyOnTV 的安装包？）")

    members = [n for n in names if n.startswith(prefix) and not n.endswith("/")]
    if not any("/assets/" in n for n in members):
        raise AdminImportError("APK 里的 admin 资源不完整（缺少 assets/）")

    tmp = ADMIN_DIR + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    total = 0
    try:
        with _import_lock:
            for n in members:
                rel = n[len(prefix):]
                if not rel or ".." in rel or rel.startswith("/") or "\\" in rel:
                    continue
                dst = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with zf.open(n) as src, open(dst, "wb") as out:
                    buf = src.read()
                    total += len(buf)
                    out.write(buf)
            if not os.path.isfile(os.path.join(tmp, "index.html")) \
                    or not os.path.isdir(os.path.join(tmp, "assets")):
                raise AdminImportError("解压后缺少 index.html 或 assets/")

            old = ADMIN_DIR + ".old"
            shutil.rmtree(old, ignore_errors=True)
            if os.path.isdir(ADMIN_DIR):
                os.replace(ADMIN_DIR, old)
            os.replace(tmp, ADMIN_DIR)
            shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return {"files": len(members), "bytes": total, "path": prefix}

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".txt": "text/plain; charset=utf-8",
    ".map": "application/json; charset=utf-8",
}

# 同步 XHR：必须在 React 脚本执行前把 token 写进 localStorage，
# 否则 restoreInitialSession 返回 null，用户会被挡在家长端的登录页。
# 默认口令 000000 是 6 位，恰好能过前端「管理密码至少 6 位」的校验；但用户若改成
# 4~5 位就过不去了，所以这段注入是必需的，不要删。
_BOOTSTRAP = """<script>
(function(){
  try{
    var x=new XMLHttpRequest();
    x.open('GET','/api/admin/session',false);
    x.send();
    if(x.status!==200)return;
    var d=JSON.parse(x.responseText||'{}');
    if(!d.token)return;
    var k='sotv-panel-sessions',m={};
    try{m=JSON.parse(localStorage.getItem(k)||'{}')||{};}catch(e){m={};}
    m[location.host]=d.token;
    localStorage.setItem(k,JSON.stringify(m));
    localStorage.setItem('sotv-panel-remember','1');
  }catch(e){}
})();
(function(){
  var HIDE_FIELDS=[
    '学习页字号','倒计时角标位置','显示剩余时间角标','打乱选项顺序',
    '允许孩子自己选年级','结合网速判断是否在看视频','后台防休眠保活',
    '强制全屏弹题'
  ];
  var HIDE_PAGES=['首页','题库','错题库','作答批改','学情与记录','多设备','设置'];
  function sweepGroups(){
    var gs=document.querySelectorAll('[data-sidebar="group"]');
    for(var i=0;i<gs.length;i++){
      var g=gs[i];
      if(g.getAttribute('data-hub-grp'))continue;
      var bs=g.querySelectorAll('[data-sidebar="menu-button"]');
      if(!bs.length)continue;
      var any=false;
      for(var j=0;j<bs.length;j++){if(bs[j].offsetParent!==null){any=true;break;}}
      // 整个分组都被藏掉了，连标题一起收起来，避免留下空的小标题
      if(!any){g.style.display='none';g.setAttribute('data-hub-grp','1');}
    }
  }
  function sweep(){
    var nodes=document.querySelectorAll('[data-slot="field"]');
    for(var i=0;i<nodes.length;i++){
      var el=nodes[i];
      if(el.getAttribute('data-hub-hidden'))continue;
      var t=(el.textContent||'');
      for(var j=0;j<HIDE_FIELDS.length;j++){
        if(t.indexOf(HIDE_FIELDS[j])>=0){el.style.display='none';el.setAttribute('data-hub-hidden','1');break;}
      }
    }
    var menus=document.querySelectorAll('[data-sidebar="menu-button"]');
    for(var n=0;n<menus.length;n++){
      var m=menus[n];
      if(m.getAttribute('data-hub-hidden'))continue;
      var label=(m.textContent||'').trim();
      for(var p=0;p<HIDE_PAGES.length;p++){
        if(label===HIDE_PAGES[p]){m.parentElement.style.display='none';m.setAttribute('data-hub-hidden','1');break;}
      }
    }
    sweepGroups();
  }
  setInterval(sweep,600);
  if(document.readyState!=='loading')sweep();
  else document.addEventListener('DOMContentLoaded',sweep);
})();
</script>"""


_GUIDE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>导入家长管理界面</title>
<style>
  :root{color-scheme:light dark}
  body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:#f5f6f8;color:#1b1e23;font:14px/1.6 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
  @media (prefers-color-scheme:dark){body{background:#131519;color:#e7e9ec}}
  .box{max-width:540px;padding:32px;text-align:center}
  h1{font-size:18px;margin:0 0 10px}
  p{margin:0 0 16px;opacity:.75;font-size:13.5px}
  .row{display:flex;gap:8px;justify-content:center;align-items:center;flex-wrap:wrap}
  input[type=file]{max-width:100%}
  button{padding:8px 18px;border-radius:8px;border:1px solid #2563eb;background:#2563eb;color:#fff;font:inherit;cursor:pointer}
  button:disabled{opacity:.5;cursor:default}
  #msg{min-height:20px;margin-top:10px;color:#b91c1c;font-size:13px}
  #msg.ok{color:#15803d}
</style>
</head>
<body>
<div class="box">
  <h1>家长管理界面还没导入</h1>
  <p>sotv-hub 不内置 StudyOnTV 的家长端界面。<br>
  上传一个 StudyOnTV 的 APK（设备上装的那版或官网下载的都行），一次性导入，之后不用再传。</p>
  <div class="row">
    <input type="file" id="f" accept=".apk,.zip">
    <button id="go">导入</button>
  </div>
  <div id="msg"></div>
</div>
<script>
(function(){
  var f=document.getElementById('f'),go=document.getElementById('go'),msg=document.getElementById('msg');
  function say(t,ok){msg.textContent=t;msg.className=ok?'ok':'';}
  go.onclick=function(){
    var file=f.files[0];
    if(!file){say('先选一个 APK 文件');return;}
    say('上传并解压中…',true);
    go.disabled=true;
    fetch('/api/admin/import',{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file})
      .then(function(r){return r.json().then(function(j){return {ok:r.ok,j:j};});})
      .then(function(x){
        if(x.ok){say('导入完成（'+x.j.files+' 个文件），正在刷新…',true);setTimeout(function(){location.reload();},400);}
        else{say(x.j.error||'导入失败');go.disabled=false;}
      })
      .catch(function(e){say('请求失败：'+e);go.disabled=false;});
  };
})();
</script>
</body>
</html>"""


def _inject(html: str) -> str:
    if "<base " not in html:
        html = html.replace("<head>", '<head><base href="/admin/">', 1)
    return html.replace("<head>", "<head>" + _BOOTSTRAP, 1)


def _serve(path: str, request: Request | None = None) -> FileResponse | HTMLResponse:
    rel = path.strip("/")
    if ".." in rel:
        raise HTTPException(404, "not found")
    if not has_admin():
        # 还没导入家长界面：任何 /admin 路径都回上传引导页
        return HTMLResponse(_GUIDE_HTML, headers={"Cache-Control": "no-store"})
    full = os.path.join(ADMIN_DIR, rel) if rel else os.path.join(ADMIN_DIR, "index.html")
    if os.path.isdir(full):
        full = os.path.join(full, "index.html")
    ext = os.path.splitext(full)[1].lower()
    if ext == ".html" or not os.path.exists(full):
        # hash 路由，任何未知路径都回 index.html
        with open(os.path.join(ADMIN_DIR, "index.html"), encoding="utf-8") as f:
            html = f.read()
        # 带 ?dev=<id> 表示这台是「真实设备的家长后台」（由 panel 注入代理脚本），
        # 不带则是老的「全屋模板」草稿模式。
        dev = request.query_params.get("dev") if request else ""
        if dev:
            from . import panel
            html = panel.inject(html)
        else:
            html = _inject(html)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
    return FileResponse(full, media_type=_MIME.get(ext, "application/octet-stream"))


def _template_config() -> dict:
    """模板草稿 → 前端需要的完整 config。

    模板只存可同步的字段，其余（字体、主题等设备本地项）由前端
    normalizeRules 自己补默认值，这里不塞假值。
    """
    data = template.load()
    data.pop("name", None)
    return data


def register(app, authed, raw_cookie: str, verify_session) -> None:
    """由 main.py 注入鉴权函数，避免循环导入。"""

    @app.get("/admin")
    def admin_root(request: Request):
        q = request.url.query
        return RedirectResponse("/admin/" + (f"?{q}" if q else ""), 301)

    @app.get("/admin/{path:path}")
    def admin_files(path: str, request: Request):
        return _serve(path, request)

    @app.get("/api/admin/session")
    def admin_session(request: Request):
        """给内嵌前端发一个 token；有效期等同于 hub 自己的会话。"""
        if not authed(request):
            raise HTTPException(401, "未登录 sotv-hub")
        token = request.cookies.get(raw_cookie) or ""
        if not verify_session(token):
            raise HTTPException(401, "会话已失效")
        return {"token": token, "ok": True}

    @app.post("/api/admin/import")
    async def admin_import(request: Request):
        """上传自己的 StudyOnTV APK，解出 parent-ui 存进数据目录（一次性，之后不用再传）。"""
        if not authed(request):
            raise HTTPException(401, "未登录 sotv-hub")
        body = await request.body()
        if not body:
            raise HTTPException(400, "请求体为空（需要 APK 文件内容）")
        if len(body) > MAX_APK_BYTES:
            raise HTTPException(413, "文件太大（上限 300MB）")
        try:
            res = import_apk(body)
        except AdminImportError as e:
            raise HTTPException(400, str(e)) from e
        db.add_audit("", "", "", "", "", "admin_import", "", "",
                     {"files": res["files"], "bytes": res["bytes"]}, "导入家长管理界面")
        return {"ok": True, **res}

    @app.get("/api/state")
    def virtual_state(request: Request):
        if not authed(request):
            raise HTTPException(401, "未登录")
        cfg = _template_config()
        child = {"id": "", "name": "全屋模板", "avatar": ""}
        return {
            "child": child,
            "children": [child],
            "config": cfg,
            "learning": {
                "usedMinutes": 0,
                "todayLimitMinutes": int(cfg.get("dailyMinutes", 0) or 0),
                "remainingSeconds": 0,
                "freeQuotaSeconds": 0,
                "bootFreeSeconds": 0,
                "free": False,
                "reason": "",
            },
            "questions": {"total": 0, "banks": []},
            "now": 0,
            "templateMode": True,
        }

    @app.put("/api/config")
    def virtual_save(request: Request, body: dict):
        if not authed(request):
            raise HTTPException(401, "未登录")
        current = template.load()
        # 家长界面会连同 theme / fontScale 这些设备本地项一起提交，
        # 这里静默丢弃（而不是报 400），避免整张表单保存失败。
        payload = {
            k: v for k, v in body.items()
            if k != "name" and k in config.ALLOWED and k not in config.DENIED
        }
        merged = {**current, **payload}
        try:
            template.save(merged)
        except Exception as exc:
            raise HTTPException(400, f"模板校验失败：{exc}") from exc
        return {"config": _template_config(), "ok": True}

    @app.get("/api/device")
    def virtual_device(request: Request):
        if not authed(request):
            raise HTTPException(401, "未登录")
        # localOnly=True 让前端跳过「检查更新」那一整套动作
        return {
            "id": "sotv-hub",
            "name": "全屋模板（sotv-hub）",
            "version": config.VERSION,
            "localOnly": True,
            "templateMode": True,
        }

    @app.get("/api/children")
    def virtual_children(request: Request):
        if not authed(request):
            raise HTTPException(401, "未登录")
        return {"items": [{"id": "", "name": "全屋模板"}], "active": ""}

    @app.get("/api/questions/meta")
    def virtual_meta(request: Request):
        if not authed(request):
            raise HTTPException(401, "未登录")
        cfg = _template_config()
        return {
            "subjects": cfg.get("quizSubjects") or [],
            "levels": cfg.get("quizLevels") or [],
            "banks": cfg.get("quizBanks") or [],
        }

    @app.get("/api/reviews")
    def virtual_reviews(request: Request):
        return {"items": [], "total": 0}

    @app.get("/api/update")
    def virtual_update(request: Request):
        return {"checking": False, "hasUpdate": False, "latest": "", "current": config.VERSION}

    @app.post("/api/update/check")
    def virtual_update_check(request: Request):
        return {"checking": False, "hasUpdate": False}

    @app.post("/api/logout")
    def virtual_logout():
        return {"ok": True}
