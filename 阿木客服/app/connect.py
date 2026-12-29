"""Only the documented Douyin mini-app endpoints, with session-only credentials."""
import json, urllib.request, urllib.parse, urllib.error, time
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def request(endpoint,token,params,body=None):
    url='https://open.douyin.com/api/apps/v1/item/'+endpoint+'/?'+urllib.parse.urlencode(params)
    data=None if body is None else json.dumps(body,ensure_ascii=False).encode()
    req=urllib.request.Request(url,data=data,headers={'access-token':token,'Content-Type':'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=12) as resp:
            obj=json.loads(resp.read(5_000_000))
    except Exception:raise ValueError('抖音请求未获有效回执，请核对网络与应用权限。') from None
    data=obj.get('data') or {}
    extra=data.get('extra') or obj.get('extra') or {}
    code=obj.get('err_no') or data.get('error_code') or extra.get('error_code') or obj.get('error_code') or 0
    if code:raise ValueError('抖音返回错误 '+str(code)[:12]+'，请核对权限、令牌和作品编号。')
    return data['data'] if isinstance(data.get('data'),dict) else data

def fetch(openid,item,token,replies,write):
    if not all((openid,item,token)):raise ValueError('请填入已授权的 Open ID、作品 Item ID 和访问令牌。')
    def pages(parent):
        cursor=0;seen=set()
        for _ in range(200):
            params=dict(item_id=item,open_id=openid,cursor=cursor,count=50,sort_type='time')
            if parent:params['comment_id']=parent
            data=request('list_comment_reply' if parent else 'list_comment',token,params)
            if not isinstance(data.get('list'),list):raise ValueError('未收到评论列表，请检查权限。')
            rows=data['list']
            write(rows,parent)
            yield from rows
            if not data.get('has_more'):return
            cursor=data.get('cursor')
            if cursor is None or str(cursor) in seen:raise ValueError('分页中断，已保留获取的评论。')
            seen.add(str(cursor));time.sleep(.12)
        raise ValueError('已达单次分页上限，结果可能不完整。')
    roots=list(pages(''))
    if replies:
        for row in roots:
            if row.get('reply_comment_total') and row.get('comment_id'):
                list(pages(row['comment_id']))

def reply(openid,item,token,cid,text):
    if not all([openid,item,token,cid,text.strip()]):raise ValueError('缺少授权或原评论标识。')
    data=request('reply_comment',token,dict(open_id=openid),dict(item_id=item,comment_id=cid,content=text))
    receipt=data.get('comment_id') or (data.get('comment') or {}).get('comment_id')
    if not receipt:raise ValueError('未收到平台回复编号。')
    return str(receipt)
