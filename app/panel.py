"""设备家长后台：把设备自己的 /admin/ 界面直接嵌进 hub，不需要再输一次密码。

为什么不用 iframe 直连 ``http://IP:8099/admin/``：
admin 的登录态存在「设备 origin」的 localStorage 里，跨域没法由 hub 注入，
结果就是每台设备、每个浏览器都要手输一次家长密码。而 hub 手里本来就有密码。

做法：
1. iframe 指向同源的 ``/admin/?dev=<id>``。服务端发的还是同一份 admin 产物，
   额外注入一小段脚本：
     - 用同步 XHR 取一次设备真令牌，按 admin 的约定写进 localStorage；
     - 把 ``fetch('/api/*')`` 改写成 ``fetch('/dapi/<id>/*')``。
   admin 全程只用 fetch（17 处，没有 WebSocket / EventSource / XHR），所以覆盖
   fetch 一个口子就够，不用 fork 前端。
2. ``/dapi/<id>/<path>`` 是纯代理，转发到设备的 ``/api/<path>``。

为什么必须做路径隔离：hub 自己也占了 ``/api/password``、``/api/logout``、
``/api/backup``，不隔离就会互相串台（比如 admin 里点「退出」会把 hub 退出）。
"""
from __future__ import annotations

import logging
import time

import httpx
from fastapi import HTTPException, Request, Response

from . import client, crypto, db

log = logging.getLogger("sotv-hub.panel")

# 设备端接口可能很慢（导出日志、打包备份），代理给足时间
PROXY_TIMEOUT = httpx.Timeout(60.0, connect=5.0)

# 只转发这几个头，其余（host / content-length / accept-encoding）交给 httpx 自己算
_FORWARD_HEADERS = ("content-type", "accept", "accept-language", "content-disposition")

_BOOTSTRAP = """<script>
(function(){
  var dev=new URLSearchParams(location.search).get('dev');
  if(!dev)return;                       // 没带 dev 就是模板模式，交给原来的逻辑
  var P='/dapi/'+encodeURIComponent(dev);
  var TOKEN_KEY='sotv-panel-sessions';
  var REAL='';
  function store(token){
    if(!token)return;
    var m={};
    try{m=JSON.parse(localStorage.getItem(TOKEN_KEY)||'{}')||{};}catch(e){m={};}
    m[location.host]=token;
    localStorage.setItem(TOKEN_KEY,JSON.stringify(m));
    localStorage.setItem('sotv-panel-remember','1');
  }
  try{
    var x=new XMLHttpRequest();
    x.open('GET',P+'/__session',false);
    x.send();
    if(x.status===200){
      var d=JSON.parse(x.responseText||'{}');
      store(d.token);
      REAL=d.host||'';
    }
  }catch(e){}

  // 界面左下角「被控设备」显示的是 location.host —— 在 hub 里就是 NAS 的地址，
  // 会让人以为在管 NAS。换成设备真实地址（只替换完全相同的文本节点，不碰别的）。
  if(REAL&&REAL!==location.host){
    var tick=0;
    var timer=setInterval(function(){
      try{
        var w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT,null,false),t;
        while((t=w.nextNode())){if(t.nodeValue===location.host)t.nodeValue=REAL;}
      }catch(e){}
      if(++tick>=40)clearInterval(timer);
    },1500);
  }

  var of=window.fetch;
  window.fetch=function(i,init){
    try{
      var u=typeof i==='string'?i:(i&&i.url);
      if(u&&u.charAt(0)==='/'&&u.indexOf('/api/')===0){
        var nu=P+u.slice(4);
        i=(typeof i==='string')?nu:new Request(nu,i);
      }
    }catch(e){}
    return of.call(this,i,init);
  };

  // 令牌过期时 admin 会把自己踢回登录页；这里顺手换个新的再刷新一次
  window.addEventListener('unhandledrejection',function(ev){
    var s=String(ev.reason&&ev.reason.message||ev.reason||'');
    if(s.indexOf('401')<0)return;
    if(sessionStorage.getItem('hub-panel-retried')==='1')return;
    sessionStorage.setItem('hub-panel-retried','1');
    location.reload();
  });
})();
</script>"""


def inject(html: str) -> str:
    """给 admin 的 index.html 加上设备面板用的补丁脚本。"""
    if "<base " not in html:
        html = html.replace("<head>", '<head><base href="/admin/">', 1)
    return html.replace("<head>", "<head>" + _BOOTSTRAP, 1)


async def _relogin(dev: dict, c: httpx.AsyncClient) -> str:
    """用保险箱里的密码换一张新令牌，并写回库。"""
    pass_enc = dev.get("pass_enc") or ""
    if not pass_enc:
        raise client.NeedPassword()
    token, ttl = await client.login(dev, crypto.vault.decrypt(pass_enc), c)
    enc = crypto.vault.encrypt(token)
    exp = int(time.time()) + ttl
    db.save_session(dev["id"], enc, exp)
    dev["session_enc"] = enc
    dev["session_exp"] = exp
    return token


def register(app, authed) -> None:
    @app.api_route("/dapi/{device_id}/{path:path}",
                   methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def device_panel_api(device_id: str, path: str, request: Request):
        if not authed(request):
            raise HTTPException(status_code=401, detail="未登录 sotv-hub")
        dev = db.get_device(device_id, with_secret=True)
        if not dev:
            raise HTTPException(status_code=404, detail="设备不存在")

        if path == "__session":
            try:
                async with client.new_client() as c:
                    token = await client.ensure_session(dev, c)
            except client.NeedPassword as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
            except client.AuthError as e:
                raise HTTPException(status_code=401, detail=str(e)) from e
            except client.DeviceError as e:
                raise HTTPException(status_code=502, detail=str(e)) from e
            return {"token": token, "name": dev["name"], "version": dev.get("version") or "",
                    "host": f"{dev['ip']}:{int(dev.get('port') or 8099)}"}

        body = await request.body()
        # 不用客户端带来的 Authorization：那份令牌可能是过期的，
        # 统一用服务端保险箱里的（ensure_session 会按需重登并续期）。
        headers = {k: v for k, v in request.headers.items() if k.lower() in _FORWARD_HEADERS}
        url = f"{client.base_url(dev)}/api/{path}"
        params = list(request.query_params.multi_items())

        try:
            async with client.new_client() as c:
                token = await client.ensure_session(dev, c)
                headers["Authorization"] = f"Bearer {token}"
                r = await c.request(request.method, url, params=params,
                                    content=body, headers=headers, timeout=PROXY_TIMEOUT)
                if r.status_code == 401:
                    # 设备端会话被清了（例如在面板里点了「退出」）。hub 手里的令牌
                    # 还没到期，所以 ensure_session 不会自己重登 —— 这里用密码换一张。
                    token = await _relogin(dev, c)
                    headers["Authorization"] = f"Bearer {token}"
                    r = await c.request(request.method, url, params=params,
                                        content=body, headers=headers, timeout=PROXY_TIMEOUT)
        except client.NeedPassword as e:
            raise HTTPException(status_code=400,
                                detail=f"{dev['name']} 还没有保存家长密码，先在设备页补上") from e
        except client.AuthError as e:
            raise HTTPException(status_code=401, detail=str(e)) from e
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"连不上 {dev['name']}：{e}") from e

        out = Response(content=r.content, status_code=r.status_code)
        ctype = r.headers.get("content-type")
        if ctype:
            out.headers["content-type"] = ctype
        disp = r.headers.get("content-disposition")
        if disp:
            out.headers["content-disposition"] = disp
        out.headers["cache-control"] = "no-store"
        return out
