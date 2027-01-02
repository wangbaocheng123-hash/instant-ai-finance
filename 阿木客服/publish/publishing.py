"""Local publishing checklist. A task is a frozen draft, never a network request."""
import hashlib
import json
import os
import secrets
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path

import browser
import mediafiles
from formats import WEB_SITES, import_record
from mediafiles import PLATFORMS

PENDING_ACCOUNT = '当前登录账号（待核对）'
PORTALS = {k: url for k, url in {
    'xhs': 'https://creator.xiaohongshu.com/publish/publish',
    'dy': 'https://creator.douyin.com/creator-micro/content/upload',
    'wxv': 'https://channels.weixin.qq.com/platform/post/create',
    'bili': 'https://member.bilibili.com/platform/upload/video/frame',
}.items() if k in WEB_SITES}


def init(desk):
    desk.conn.executescript("""
        CREATE TABLE IF NOT EXISTS pub_settings(
            id INTEGER PRIMARY KEY CHECK(id=1), root TEXT NOT NULL DEFAULT '',
            accounts TEXT NOT NULL DEFAULT '{}');
        INSERT OR IGNORE INTO pub_settings(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS pub_works(
            id TEXT PRIMARY KEY, path TEXT NOT NULL, path_key TEXT NOT NULL UNIQUE, split_file TEXT NOT NULL DEFAULT '',
            source_id TEXT NOT NULL, source_label TEXT NOT NULL DEFAULT '', files TEXT NOT NULL, draft TEXT NOT NULL,
            rev INTEGER NOT NULL CHECK(rev>0));
        CREATE UNIQUE INDEX IF NOT EXISTS pub_source ON pub_works(source_id) WHERE source_id<>'';
        CREATE TABLE IF NOT EXISTS pub_jobs(
            id TEXT PRIMARY KEY, workId TEXT NOT NULL REFERENCES pub_works(id),
            platform TEXT NOT NULL, account TEXT NOT NULL, account_key TEXT NOT NULL,
            snapshot TEXT NOT NULL, video_sample TEXT NOT NULL DEFAULT '', state TEXT NOT NULL CHECK(
                state IN ('ready','unknown','review','done','cancelled')),
            vid TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
            created TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS pub_once ON pub_jobs(workId,platform,account_key)
            WHERE state<>'cancelled';
        CREATE TABLE IF NOT EXISTS pub_events(
            job TEXT NOT NULL REFERENCES pub_jobs(id), ts TEXT NOT NULL,
            state TEXT NOT NULL, note TEXT NOT NULL);
    """)
    with desk.conn as db:
        # Public links remain unique across accounts. A locally entered number
        # may repeat on another account. Upgrade both constraints atomically.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='pub_local_receipt'").fetchone():
            db.execute('BEGIN IMMEDIATE')
            db.execute('DROP INDEX IF EXISTS pub_receipt')
            db.execute("""CREATE UNIQUE INDEX pub_receipt ON pub_jobs(platform,vid)
                          WHERE state='done' AND url<>''""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS pub_local_receipt
                          ON pub_jobs(platform,account_key,vid) WHERE state='done' AND url=''""")
        for table, column in (('pub_jobs','video_sample'), ('pub_works','source_label'), ('pub_works','split_file')):
            if column not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS pub_video_once
                      ON pub_jobs(platform,account_key,video_sample)
                      WHERE state<>'cancelled' AND video_sample<>''""")


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _text(value, limit=4096):
    _check(isinstance(value, str) and len(value) <= limit and '\0' not in value,
           '发布资料包含无效或过长的文字，请检查。')
    return value


def _tags(items):
    _check(isinstance(items, list) and len(items) <= 500, '关键词和话题须为文字列表。')
    tags = (_text(t, 128).strip().lstrip('#＃').strip() for t in items)
    return list(dict.fromkeys(t for t in tags if t))


def _key(value):
    return unicodedata.normalize('NFKC', value).strip().casefold()


def _draft(data, name, defaults=None):
    """Whitelist fields. An explicit empty platform override differs from inheritance."""
    _check(isinstance(data, dict) and data.get('schema', 1) == 1, '发布资料版本或格式不支持。')
    common, overrides = data.get('common', {}), data.get('platforms', {})
    _check(isinstance(common, dict) and isinstance(overrides, dict), '请检查通用稿和平台稿的格式。')
    selected = data.get('selected', []) if defaults is None else []
    _check(isinstance(selected, list) and all(isinstance(k, str) and k in PLATFORMS for k in selected),
           '请选择有效的发布平台。')
    base = dict(title=_text(common.get('title', '')), body=_text(common.get('body', ''), 50000),
                tags=_tags(common.get('tags', [])))
    pool = _tags(data.get('keywords', [])) + base['tags']
    sites = {}
    for k in PLATFORMS:
        raw = overrides.get(k, {})
        _check(isinstance(raw, dict), '请检查平台稿的格式。')
        account = _text(raw.get('account', ''), 256).strip() or (defaults or {}).get(k, '')
        entry = dict(account=account, mount=_text(raw.get('mount', '')))
        for kind in ('video', 'cover'):
            file = _text(raw.get(kind, ''), 255)
            _check(not any(c in file for c in '/\\:') and file not in ('.', '..'), '绑定素材请只填写文件名。')
            entry[kind] = file
        for key in ('title', 'body'):
            if key in raw:
                entry[key] = _text(raw[key], 50000 if key == 'body' else 4096)
        if 'tags' in raw:
            entry['tags'] = _tags(raw['tags'])
            pool.extend(entry['tags'])
        sites[k] = entry
    return dict(name=_text(data.get('name', ''), 512).strip() or name, common=base,
                keywords=_tags(list(dict.fromkeys(pool))), platforms=sites,
                selected=list(dict.fromkeys(selected)))


def _work(row):
    _check(row is not None, '找不到该作品，请刷新作品库。')
    draft = json.loads(row['draft'])
    files = json.loads(row['files'])
    # Backfill newly available destinations in memory. Do not change the
    # stored revision, original selections or any existing platform draft.
    split = row['split_file']
    if any(k not in draft['platforms'] for k in PLATFORMS):
        covers = [f['name'] for f in files if split and not f.get('manualOnly')
                  and Path(f['name']).suffix.lower() in mediafiles.EXTENSIONS['cover']
                  and Path(f['name']).stem.lower() == Path(split).stem.lower()]
        for k in PLATFORMS:
            draft['platforms'].setdefault(k, dict(account='', mount='', video=split,
                                                   cover=covers[0] if len(covers) == 1 else ''))
    return dict(id=row['id'], sourceId=row['source_label'] or row['source_id'],
                path=row['path'], splitFile=split, files=files,
                name=draft['name'], rev=row['rev'], draft=draft)


def get_work(desk, id):
    return _work(desk.conn.execute('SELECT * FROM pub_works WHERE id=?', (_text(id),)).fetchone())


def _job(row):
    _check(row is not None, '找不到该发布任务，请刷新记录。')
    job = json.loads(row['snapshot'])
    job.update({k:row[k] for k in ('id','workId','platform','account','state','vid','url','note','created','updated')})
    return job


def get_job(desk, id):
    return _job(desk.conn.execute('SELECT * FROM pub_jobs WHERE id=?', (_text(id),)).fetchone())


def published(desk):
    rows = desk.conn.execute("SELECT * FROM pub_jobs WHERE state='done' ORDER BY rowid DESC")
    return [dict(platform=r['platform'], account=r['account'], vid=r['vid'],
                 title=json.loads(r['snapshot'])['title'], url=r['url']) for r in rows]


def _settings(db):
    root, accounts = db.execute('SELECT root,accounts FROM pub_settings WHERE id=1').fetchone()
    return dict(root=root, defaults=json.loads(accounts))


def _load(db):
    return dict(**_settings(db), portals=list(PORTALS),
                works=[_work(r) for r in db.execute('SELECT * FROM pub_works ORDER BY rowid DESC')],
                jobs=[_job(r) for r in db.execute('SELECT * FROM pub_jobs ORDER BY rowid DESC')])


def _video_manifest(folder, file):
    """Only an exact per-file sidecar may override a new split draft."""
    path = Path(folder) / (file + '.发布资料.json')
    try:
        stat = mediafiles._ordinary(path)
    except FileNotFoundError:
        return {}
    return mediafiles._manifest(path, stat.st_size)


def _split(scanned, only, confirmed, selected):
    """Build per-file drafts. A directory manifest never supplies per-video data."""
    works, warnings = [], list(scanned['warnings'])
    _check(isinstance(selected, list) and all(isinstance(k, str) and k in PLATFORMS for k in selected),
           '请选择有效的发布平台。')
    selected = list(dict.fromkeys(selected))
    total = 0
    common = {'封面', '封面_3x4', '封面_16x9'} | {label.lower()+'_封面' for label in PLATFORMS.values()}
    for folder in scanned['works']:
        if folder.get('manifest') and not confirmed:
            warnings.append(folder['name'] + '：已有目录级发布资料，未按视频拆分。')
            continue
        videos, images = [], {}
        for f in folder['files']:
            path = Path(f['name'])
            if path.suffix.lower() in mediafiles.EXTENSIONS['video']:
                videos.append(f)
            elif path.suffix.lower() in mediafiles.EXTENSIONS['cover']:
                images.setdefault(path.stem.lower(), []).append(f)
        # A file whose stem matches another video is not a common cover.
        video_stems = [Path(f['name']).stem.lower() for f in videos]
        shared = [f for key, group in images.items() if (len(videos) == 1 or key in common) and key not in video_stems
                  for f in group]
        for video, key in zip(videos, video_stems):
            file = video['name']
            if only and file != only:
                continue
            name = Path(file).stem.strip()
            matches = images.get(key, [])
            bind = len(matches) == 1 and video_stems.count(key) == 1
            cover = matches[0]['name'] if bind else ''
            files = [video]
            files.extend(f if bind else dict(f, manualOnly=True) for f in matches)
            require_choice = len(videos) > 1 or (matches and not bind)
            files.extend(dict(f, manualOnly=True) if require_choice else f for f in shared)
            if matches and not bind:
                warnings.append(file + '：同名图片或成片不唯一，请手动选择封面。')
            try:
                manifest = _video_manifest(folder['path'], file)
            except (ValueError, OSError) as exc:
                warnings.append(f'已跳过 {file}，独立发布资料无法读取：{exc}')
                continue
            initial = dict(manifest)
            initial['common'] = {'title':name, **manifest.get('common', {})}
            initial['platforms'] = {}
            for k in PLATFORMS:
                entry = manifest.get('platforms', {}).get(k, {})
                initial['platforms'][k] = {'cover':cover, **entry, 'video':file}
            item = dict(path=folder['path'], name=name, splitFile=file, files=files,
                        manifest=manifest, initial=initial, selected=selected)
            total += len(_dump([initial, files]).encode('utf-8'))
            _check(total <= mediafiles.MAX_LIBRARY_METADATA, '分稿资料总量过大，请分批导入。')
            works.append(item)
    if only:
        _check(len(works) <= 1, '不同目录中存在同名视频，请直接选择目标视频所在的文件夹。')
        if not works:
            warnings.append('没有找到可导入的指定视频，请核对文件名和目录。')
    return dict(works=works, warnings=warnings)


def _import(db, scanned, path, library):
    settings = _settings(db)
    warnings, imported = list(scanned['warnings']), []
    for item in scanned['works']:
        folder = str(item['path'])
        key = os.path.normcase(os.path.normpath(folder))
        split_file = item.get('splitFile', '')
        if split_file:
            # A colon-prefixed namespace cannot collide with a canonical absolute directory.
            key = 'split:' + _dump([key, os.path.normcase(split_file)])
        files = _dump(item['files'])
        old = db.execute('SELECT * FROM pub_works WHERE path_key=?', (key,)).fetchone()
        manifest = item.get('manifest') or {}
        try:
            _check(isinstance(manifest, dict), '发布资料须为 JSON 对象。')
            label = _text(manifest.get('id', ''), 512).strip()
            source = _key(label)
            if old:
                if source == old['id'] and old['source_id']:
                    source, label = old['source_id'], old['source_label']
                _check(not source or not old['source_id'] or source == old['source_id'],
                       '作品编号已改变，未覆盖原作品。')
                wid = old['id']
                db.execute('UPDATE pub_works SET files=?,source_id=?,source_label=?,split_file=?,rev=rev+1 WHERE id=?',
                           (files, source or old['source_id'], label or old['source_label'], split_file, wid))
                if manifest:
                    warnings.append(item['name'] + '：已刷新素材，保留工作台内的原稿。')
            else:
                draft = _draft(item.get('initial', manifest), item['name'], settings['defaults'])
                if split_file:
                    draft['selected'] = item['selected']
                wid = secrets.token_hex(16)
                db.execute('INSERT INTO pub_works(id,path,path_key,split_file,source_id,source_label,files,draft,rev) VALUES(?,?,?,?,?,?,?,?,1)',
                           (wid, folder, key, split_file, source, label, files, _dump(draft)))
            imported.append(wid)
        except sqlite3.IntegrityError:
            warnings.append(item['name'] + '：同一作品编号已在其他目录登记，请核对。')
        except ValueError as exc:
            warnings.append(item['name'] + '：' + str(exc))
    if library:
        db.execute('UPDATE pub_settings SET root=? WHERE id=1', (os.path.normpath(path),))
    return dict(imported=imported, warnings=warnings)


def _save(db, work, data):
    draft = _draft(data, work['name'])
    defaults = _settings(db)['defaults']
    for k, site in draft['platforms'].items():
        if site['account'] and _key(site['account']) != _key(PENDING_ACCOUNT):
            defaults[k] = site['account']
    db.execute('UPDATE pub_settings SET accounts=? WHERE id=1', (_dump(defaults),))
    db.execute('UPDATE pub_works SET draft=?,rev=rev+1 WHERE id=?', (_dump(draft), work['id']))
    return dict(rev=work['rev']+1)


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _sample(work, file):
    """Duplicate guard only. Edits outside sampled blocks may be indistinguishable."""
    path = mediafiles.verify(work, file, 'video')
    size = next(f['size'] for f in work['files'] if f['name'] == file)
    chunk = 128 * 1024
    count = size if size <= 3 * chunk else chunk
    digest = hashlib.sha256(str(size).encode('ascii'))
    try:
        with path.open('rb') as stream:
            for offset in sorted({0, (size-count)//2, size-count}):
                stream.seek(offset)
                data = stream.read(count)
                _check(len(data) == count, '成片读取不完整，请重新扫描。')
                digest.update(data)
    except OSError:
        raise ValueError('无法读取成片，请确认文件仍可用。') from None
    mediafiles.verify(work, file, 'video')
    return digest.hexdigest()


def _prepare(db, work, targets):
    """Complete file I/O before BEGIN IMMEDIATE. Recheck the revision under the lock."""
    draft, seen, samples, plans = work['draft'], set(), {}, []
    _check(isinstance(targets, list) and 0 < len(targets) <= len(PLATFORMS), '请勾选要发布的平台。')
    for target in targets:
        _check(isinstance(target, dict), '请核对发布目标。')
        k = target.get('platform')
        _check(isinstance(k, str) and k in PLATFORMS and k in draft['selected'] and k not in seen,
               '请选择有效且不重复的发布平台。')
        seen.add(k)
        site = {**draft['common'], **draft['platforms'][k]}
        label = PLATFORMS[k]
        account = site['account']
        _check(account and site['title'].strip(), label + '的账号或标题为空。')
        _check(k == 'dy' or _key(account) != _key(PENDING_ACCOUNT), label + '请填写目标账号。')
        snap = {f:site[f] for f in ('title', 'body', 'tags', 'mount')}
        snap.update(name=work['name'], path=work['path'], files=[])
        for kind in ('video', 'cover'):
            if kind == 'cover':
                images = [f for f in work['files'] if Path(f['name']).suffix.lower() in mediafiles.EXTENSIONS['cover']]
                if k == 'dy' and (site[kind] == '@frame' or (not images and not site[kind])):
                    _check(target.get('cover', '') in ('', '@frame'), '已使用抖音选帧，请重新核对封面。')
                    snap['cover'] = ''
                    continue
                if not site[kind] and images and all(f.get('manualOnly') for f in images):
                    raise ValueError(label + '共用或同名封面请手选。')
            eligible = work if site[kind] else dict(work, files=[f for f in work['files'] if not f.get('manualOnly')])
            file = mediafiles.match(eligible, k, kind, site[kind])
            _check(file == target.get(kind), label + '素材选择已变化，请重新核对。')
            mediafiles.verify(work, file, kind)
            snap[kind] = file
            snap['files'].append(next(f for f in work['files'] if f['name'] == file))
        if snap['video'] not in samples:
            samples[snap['video']] = _sample(work, snap['video'])
        sample = samples[snap['video']]
        # Pre-sampling records can still prevent duplicate submissions if the
        # original file remains accessible and its frozen metadata matches.
        legacy = db.execute("""SELECT snapshot FROM pub_jobs WHERE platform=?
                                AND (account_key=? OR account_key=? OR ?)
                                AND video_sample='' AND state<>'cancelled' AND workId<>?""",
                            (k, _key(account), _key(PENDING_ACCOUNT), _key(account) == _key(PENDING_ACCOUNT),
                             work['id'])).fetchall()
        for row in legacy:
            old = json.loads(row['snapshot'])
            if not any(f['name'] == old['video'] and f['size'] == snap['files'][0]['size']
                       for f in old.get('files', [])):
                continue
            try:
                previous = _sample(old, old['video'])
            except ValueError:
                raise ValueError(label + '该账号有同大小的旧成片无法核对，请先检查任务和原文件。') from None
            _check(previous != sample, label + '该账号的旧任务已登记相同成片，请核对。')
        plans.append((k, account, sample, _dump(snap)))
    return plans


def _create(db, work, plans):
    ts = _now()
    for k, account, sample, snapshot in plans:
        # Until the destination is known, the placeholder can mean any Douyin account.
        if k == 'dy':
            conflict = db.execute("""SELECT 1 FROM pub_jobs WHERE platform='dy' AND state<>'cancelled'
                                      AND (workId=? OR video_sample=?) AND (account_key=? OR ?) LIMIT 1""",
                                  (work['id'], sample, _key(PENDING_ACCOUNT),
                                   _key(account) == _key(PENDING_ACCOUNT))).fetchone()
            _check(not conflict, '抖音已有相同作品或成片的任务，账号待核对，请先查看任务记录。')
        jid = secrets.token_hex(16)
        try:
            db.execute("""INSERT INTO pub_jobs(id,workId,platform,account,account_key,snapshot,video_sample,state,created,updated)
                          VALUES(?,?,?,?,?,?,?,'ready',?,?)""",
                       (jid, work['id'], k, account, _key(account), snapshot, sample, ts, ts))
        except sqlite3.IntegrityError:
            raise ValueError(PLATFORMS[k] + '该账号已有此作品或成片取样相同的任务，请查看任务记录。') from None
        db.execute("INSERT INTO pub_events VALUES(?,?,'ready','')", (jid, ts))


def _state(desk, p):
    job = get_job(desk, p.get('id'))
    state = p.get('state')
    allowed = {'ready':('review', 'unknown', 'done', 'cancelled'),
               'unknown':('done', 'cancelled'), 'review':('done', 'cancelled')}
    _check(state in allowed.get(job['state'], ()), '任务状态已变化，不能执行此操作。')
    note = _text(p.get('note', '')).strip()
    _check(state != 'cancelled' or note, '请核实尚未发布并填写取消原因。')
    url = vid = ''
    if state == 'done':
        raw_url = _text(p.get('url', '')).strip()
        raw_id = _text(p.get('vid', ''), 200).strip()
        platform = job['platform']
        if platform in PORTALS:
            _check(not raw_id, '请只填写作品完整链接。')
            link = browser.work_url(raw_url)
            _check(link['platform'] == platform, '作品链接与任务平台不符。')
            url, vid = link['canonical'], platform + ':' + link['item']
        else:
            _check(platform in PLATFORMS and raw_id and not raw_url, '请只填写对应平台的作品编号。')
            vid, url, site = import_record(dict(vid=raw_id), dict(platform=platform))
            _check(site == platform and not url and not vid.startswith(platform + ':~'),
                   '请核对作品编号，不要填写标题或链接。')
    ts = _now()
    try:
        desk.conn.execute('UPDATE pub_jobs SET state=?,url=?,vid=?,note=?,updated=? WHERE id=?',
                          (state, url, vid, note, ts, job['id']))
    except sqlite3.IntegrityError:
        raise ValueError('此作品链接已登记到其他任务，请核对。' if url else
                         '该账号的作品编号已登记到其他任务，请核对。') from None
    desk.conn.execute('INSERT INTO pub_events VALUES(?,?,?,?)', (job['id'], ts, state, note))
    if state == 'done':
        desk.cache = None


def call(desk, op, p):
    db = desk.conn
    if op == 'publish.load':
        return _load(db)
    _check(not desk.demo, '体验模式不能修改发布资料，请先退出示例。')
    extra = {}
    if op == 'publish.import':
        path, library = _text(p.get('path'), 32767).strip(), p.get('library', False)
        _check(os.path.isabs(path) and isinstance(library, bool), '请选择完整的作品目录。')
        split, only = p.get('split', False), _text(p.get('only', ''), 255)
        _check(isinstance(split, bool) and (not only or split), '请确认是否按每条视频单独导入。')
        _check(not any(c in only for c in '/\\:') and only not in ('.', '..'), '请只填写视频文件名。')
        scanned = mediafiles.scan(path, library)
        if split:
            scanned = _split(scanned, only, p.get('confirmSplit') is True, p.get('selected', []))
    elif op == 'publish.create':
        work = get_work(desk, p.get('id'))
        _check(type(p.get('rev')) is int and p['rev'] == work['rev'], '作品已变化，请刷新后重新核对。')
        plans = _prepare(db, work, p.get('targets'))
    with db:
        db.execute('BEGIN IMMEDIATE')
        if op == 'publish.import':
            extra = _import(db, scanned, path, library)
        elif op == 'publish.state':
            _state(desk, p)
        elif op in ('publish.save', 'publish.create', 'publish.remove'):
            work = get_work(desk, p.get('id'))
            if op == 'publish.remove':
                _check(not db.execute('SELECT 1 FROM pub_jobs WHERE workId=?', (work['id'],)).fetchone(),
                       '已有发布任务记录，不能移除该作品。')
                db.execute('DELETE FROM pub_works WHERE id=?', (work['id'],))
            else:
                _check(type(p.get('rev')) is int and p['rev'] == work['rev'], '作品已变化，请刷新后重新核对。')
                if op == 'publish.save':
                    return _save(db, work, p.get('draft'))
                _create(db, work, plans)
        else:
            raise ValueError('不支持该发布操作。')
    return dict(**_load(db), **extra)
