#!/usr/bin/env python3
"""트오세 도구 - 공지 자동 수집

GitHub Actions가 1시간마다 실행해요.
- 스팀(트리 오브 세이비어, app 2178420) 공지·이벤트
- 공식 홈페이지(treeofsavior.com, 글로벌) 뉴스

만드는 파일 (data/ 폴더)
- notices.json        : 메인 페이지 "최근 공지사항"에 보이는 목록 (스팀 5, 공식 5)
- steam_events.json   : 스팀 공지 원문 (주간 이벤트 정리용)
- official_posts.json : 공식 홈페이지 공지 원문 (주간 이벤트 정리용)

공식 홈페이지 제목은 영어라서 규칙(아래 RULES)과 data/title_ko.json 사전으로 한글로 바꿔요.
사전에 없는 제목은 영어 그대로 두고 notices.json 의 untranslated 에 적어 둬요.
한 사이트를 못 읽으면 그 사이트 자료는 이전 것을 그대로 둬요.
"""
import html
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, 'data')
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0 Safari/537.36')

STEAM_URL = ('https://store.steampowered.com/events/ajaxgetadjacentpartnerevents/'
             '?appid=2178420&count_before=0&count_after=30&lang_list=4_0')
OFFICIAL_LIST = 'https://treeofsavior.com/page/news/'
OFFICIAL_VIEW = 'https://treeofsavior.com/page/news/view.php?n='

MONTHS = {m: i + 1 for i, m in enumerate(
    'January February March April May June July August September October November December'.split())}


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'ko,en;q=0.8'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def load(name, default):
    try:
        with open(os.path.join(DATA, name), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(name, obj):
    """내용이 바뀌었을 때만 써요 (쓸데없는 커밋 방지)."""
    path = os.path.join(DATA, name)
    new = json.dumps(obj, ensure_ascii=False, indent=1) + '\n'
    try:
        with open(path, encoding='utf-8') as f:
            if f.read() == new:
                return False
    except OSError:
        pass
    with open(path, 'w', encoding='utf-8') as f:
        f.write(new)
    return True


def strip_tags(s):
    s = re.sub(r'(?is)<(script|style)\b.*?</\1>', ' ', s)
    s = re.sub(r'(?i)<br\s*/?>|</(p|div|li|tr|h\d)>', '\n', s)
    s = re.sub(r'<[^>]+>', ' ', s)
    s = html.unescape(s).replace('\xa0', ' ')
    s = re.sub(r'[ \t]+', ' ', s)
    return re.sub(r'\n\s*\n+', '\n', s).strip()


# ---------------- 스팀 ----------------
def fetch_steam():
    data = json.loads(get(STEAM_URL))
    if not data.get('success') or not data.get('events'):
        raise RuntimeError('steam: empty response')
    out = []
    for e in data['events']:
        ab = e.get('announcement_body') or {}
        t = ab.get('posttime') or e.get('rtime32_start_time') or 0
        out.append({
            'gid': str(e.get('gid')),
            'title': (e.get('event_name') or ab.get('headline') or '').strip(),
            'type': e.get('event_type'),
            'posted': datetime.fromtimestamp(t, KST).strftime('%Y-%m-%d %H:%M'),
            'start': datetime.fromtimestamp(e['rtime32_start_time'], KST).strftime('%Y-%m-%d %H:%M') if e.get('rtime32_start_time') else None,
            'end': datetime.fromtimestamp(e['rtime32_end_time'], KST).strftime('%Y-%m-%d %H:%M') if e.get('rtime32_end_time') else None,
            'url': 'https://store.steampowered.com/news/app/2178420/view/%s?l=koreana' % e.get('gid'),
            'body': (ab.get('body') or '')[:20000],
        })
    out.sort(key=lambda x: x['posted'], reverse=True)
    return out


# ---------------- 공식 홈페이지 ----------------
def parse_date(s):
    m = re.search(r'([A-Z][a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,\s*(\d{4})', s)
    if not m or m.group(1) not in MONTHS:
        return None
    return '%s-%02d-%02d' % (m.group(3), MONTHS[m.group(1)], int(m.group(2)))


def parse_official_list(page):
    out = []
    for box in re.split(r'<div[^>]*class="news_box"', page)[1:]:
        n = re.search(r'view\.php\?n=(\d+)', box)
        h3 = re.search(r'(?s)<h3[^>]*>(.*?)</h3>', box)
        date = re.search(r'(?s)class="date[^"]*"[^>]*>(.*?)</div>', box)
        cat = re.search(r'(?s)class="category[^"]*"[^>]*>(.*?)</div>', box)
        if not (n and h3):
            continue
        out.append({
            'n': n.group(1),
            'title': strip_tags(h3.group(1)),
            'date': parse_date(strip_tags(date.group(1))) if date else None,
            'category': strip_tags(cat.group(1)) if cat else '',
            'url': OFFICIAL_VIEW + n.group(1),
        })
    return out


def fetch_official(prev):
    items = parse_official_list(get(OFFICIAL_LIST))
    if not items:
        raise RuntimeError('official: no news_box found')
    old = {p['n']: p for p in prev}
    for it in items[:10]:
        # 본문은 처음 한 번만 읽어요. 단, 제목이 바뀌면([UPDATE] 등) 다시 읽어요.
        o = old.get(it['n'])
        if o and o.get('title') == it['title'] and o.get('body'):
            it['body'] = o['body']
            continue
        try:
            page = get(OFFICIAL_VIEW + it['n'])
            # 본문: <div id="article"> 부터 목록으로 돌아가기(back_list) 전까지
            a = page.find('id="article"')
            b = page.find('id="back_list"', a)
            part = page[a:b].rsplit('<', 1)[0] if a >= 0 and b > a else page
            part = re.sub(r'(?is)<div id="staff".*?</div>', ' ', part)
            it['body'] = strip_tags('<' + part)[:20000]
        except Exception as ex:  # 본문 하나 실패해도 계속
            print('official body %s: %s' % (it['n'], ex), file=sys.stderr)
            it['body'] = (o or {}).get('body', '')
    return items


# ---------------- 제목 한글화 ----------------
def ko_date(s):
    """'December 28~29, 2026' -> '12월 28~29일', 'December 31, 2026 ~ January 1, 2027' -> '12월 31일 ~ 1월 1일'"""
    def one(m):
        mon = MONTHS[m.group(1)]
        days = m.group(2).replace(' ', '')
        return '%d월 %s일' % (mon, days)
    s = re.sub(r'\b(%s)\s+(\d{1,2}(?:\s*[~\-]\s*\d{1,2})?)(?:st|nd|rd|th)?(?:,\s*\d{4})?' % '|'.join(MONTHS), one, s)
    return re.sub(r'\(\s*(\d+월 [^)]*일)\s*\)', r'(\1)', s)


TAGS = [
    (r'\[\s*UPDATED?\s*\]', '[내용 추가]'), (r'\[\s*EDITED\s*\]', '[수정]'),
    (r'\[\s*COMPLETED?\s*\]', '[완료]'), (r'\[\s*EXTENDED\s*\]', '[연장]'),
    (r'\[\s*Event\s*\]', '[이벤트]'), (r'\[\s*Notice\s*\]', '[공지]'),
    (r'\[\s*Maintenance\s*\]', '[점검]'), (r'\[\s*GM\s*\]', '[GM]'),
]
RULES = [
    (r'^Patch Note Preview:\s*(.+)$', r'패치노트 미리보기: \1'),
    (r'^Patch Notes?:\s*(.+)$', r'패치노트: \1'),
    (r'^Patch without Maintenance:\s*(.+)$', r'점검 없는 패치: \1'),
    (r'^Scheduled Maintenance for\s*(.+)$', r'\1 정기점검 안내'),
    (r'^Temporary Maintenance for\s*(.+)$', r'\1 임시점검 안내'),
    (r'^Emergency Maintenance for\s*(.+)$', r'\1 긴급점검 안내'),
    (r'^Extended Maintenance for\s*(.+)$', r'\1 점검 연장 안내'),
    (r'^Maintenance Extension for\s*(.+)$', r'\1 점검 연장 안내'),
    (r'^Known Issues?:\s*(.+)$', r'알려진 문제: \1'),
    (r'^Known Issues?$', '알려진 문제'),
    (r'^Server Maintenance for\s*(.+)$', r'\1 서버 점검 안내'),
]


def translate(title, dic):
    """규칙·사전으로 옮길 수 있으면 한글 제목, 아니면 None."""
    if title in dic:
        return dic[title]
    rest, tags = title.strip(), ''
    while True:
        for pat, ko in TAGS:
            m = re.match(r'\s*' + pat + r'\s*', rest, re.I)
            if m:
                tags += ko + ' '
                rest = rest[m.end():]
                break
        else:
            break
    if rest in dic:
        return (tags + dic[rest]).strip()
    for pat, ko in RULES:
        m = re.match(pat, rest, re.I)
        if m:
            return (tags + ko_date(m.expand(ko))).strip()
    return None


def main():
    os.makedirs(DATA, exist_ok=True)
    dic = load('title_ko.json', {})
    dic = {k: v for k, v in dic.items() if not k.startswith('_')}
    steam = load('steam_events.json', [])
    official = load('official_posts.json', [])
    ok = 0
    try:
        steam = fetch_steam(); ok += 1
    except Exception as ex:
        print('steam failed:', ex, file=sys.stderr)
    try:
        official = fetch_official(official); ok += 1
    except Exception as ex:
        print('official failed:', ex, file=sys.stderr)
    if not ok:
        print('both sources failed; keeping previous data', file=sys.stderr)
        return 0

    untranslated = []
    off5 = []
    for p in official[:5]:
        ko = translate(p['title'], dic)
        if ko is None:
            untranslated.append(p['title'])
        off5.append({'d': (p.get('date') or '')[5:].replace('-', '.'), 't': ko or p['title'],
                     'o': p['title'], 'n': p['n']})
    notices = {
        'steam': [{'d': s['posted'][5:10].replace('-', '.'), 't': s['title'], 'id': s['gid']} for s in steam[:5]],
        'official': off5,
        'untranslated': untranslated,
    }
    old = load('notices.json', {})
    same = {k: old.get(k) for k in ('steam', 'official', 'untranslated')} == notices
    notices['updated'] = old.get('updated') if same and old.get('updated') else datetime.now(KST).strftime('%Y-%m-%d %H:%M')

    changed = [n for n, o in (('notices.json', notices), ('steam_events.json', steam),
                              ('official_posts.json', official)) if save(n, o)]
    print('changed:', ', '.join(changed) or 'nothing')
    return 0


if __name__ == '__main__':
    sys.exit(main())
