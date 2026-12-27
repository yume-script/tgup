// 텔레그램 자동 올리기 화면 (서버: tgup/service.py). YMPlayer 설정 > 자동 올리기 화면(views/settings.js renderMirror)을 옮긴 것.
(function () {
    'use strict';
    const root = document.getElementById('tgup-app');

    // ── 작은 도구 ──
    function h(tag, attrs, ...children) {
        const el = document.createElement(tag);
        for (const [k, v] of Object.entries(attrs || {})) {
            if (v === undefined || v === null || v === false) continue;
            if (k === 'class') el.className = v;
            else if (k === 'text') el.textContent = v;
            else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
            else if (k === 'dataset') Object.assign(el.dataset, v);
            else if (k === 'on') for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
            else if (k in el && typeof v !== 'string') el[k] = v;
            else el.setAttribute(k, v === true ? '' : v);
        }
        for (const c of children.flat(Infinity)) {
            if (c === null || c === undefined || c === false) continue;
            el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
        }
        return el;
    }
    const icon = (name, extra = '') => h('i', { class: `fa-solid fa-${name} ${extra}`.trim() });
    const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };
    let toastBox = null;
    function toast(message, type = 'info', ms = 3500) {
        if (!toastBox) { toastBox = h('div', { class: 'toast-box' }); document.body.appendChild(toastBox); }
        const t = h('div', { class: `toast toast-${type}`, text: message });
        toastBox.appendChild(t);
        ms = Math.max(ms, Math.min(15000, String(message).length * 70));
        setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 300); }, ms);
    }
    function modal(title, body, actions = []) {
        const close = () => wrap.remove();
        const wrap = h('div', { class: 'modal', on: { click: (e) => { if (e.target === wrap) close(); } } },
            h('div', { class: 'modal-card' },
                h('div', { class: 'modal-head' }, h('h3', { text: title }),
                    h('button', { class: 'icon-btn', title: '닫기', on: { click: close } }, icon('xmark'))),
                h('div', { class: 'modal-body' }, body),
                actions.length ? h('div', { class: 'modal-foot' }, actions) : null));
        document.body.appendChild(wrap);
        return { el: wrap, close };
    }
    async function api(path, opts = {}) {
        const init = { credentials: 'same-origin', method: opts.method || 'GET', headers: { Accept: 'application/json' } };
        if (opts.json !== undefined) { init.method = 'POST'; init.body = JSON.stringify(opts.json); init.headers['Content-Type'] = 'application/json'; }
        const res = await fetch(path, init);
        let data = null;
        try { data = await res.json(); } catch (e) { data = null; }
        if (res.status === 401 && data && data.login) { location.href = 'login'; throw new Error('로그인이 필요합니다.'); }
        if (!res.ok || (data && data.success === false)) throw new Error((data && data.error) || `HTTP ${res.status}`);
        return data;
    }
    const post = (path, json = {}) => api(path, { json });
    function field(label, input, hint) {
        return h('label', { class: 'field' }, h('span', { class: 'field-label', text: label }), input,
            hint ? h('span', { class: 'field-hint', text: hint }) : null);
    }
    const loading = () => h('div', { class: 'loading' }, icon('circle-notch', 'fa-spin'), h('span', { text: '불러오는 중...' }));
    const folderParent = (p) => {
        const m = /^([^/:]+:)(.*)$/.exec(p);   // rclone 원격 "이름:경로"
        if (m && !p.startsWith('/')) { const rest = m[2].replace(/\/+$/, ''); return rest.includes('/') ? m[1] + rest.slice(0, rest.lastIndexOf('/')) : (rest ? m[1] : ''); }
        const t = p.replace(/\/+$/, ''); return t.lastIndexOf('/') > 0 ? t.slice(0, t.lastIndexOf('/')) : (t === '' || t === '/' ? '' : '/');
    };
    const folderJoin = (p, n) => (p.endsWith('/') || p.endsWith(':') ? p + n : `${p}/${n}`);

    // ── 탭 ──
    const panes = {};
    root.querySelectorAll('[data-pane]').forEach((p) => { panes[p.dataset.pane] = p; });
    const tabs = root.querySelector('.tgup-tabs');
    function showTab(name) {
        if (!panes[name]) name = 'status';
        tabs.querySelectorAll('[data-tab]').forEach((b) => { b.classList.toggle('is-on', b.dataset.tab === name); b.setAttribute('aria-selected', b.dataset.tab === name); });
        Object.entries(panes).forEach(([k, p]) => { p.hidden = k !== name; });
        if (name === 'status') renderStatus(panes.status);
        if (name === 'rules') renderRules(panes.rules);
        if (name === 'send') renderSend(panes.send);
        if (name === 'youtube') renderYoutube(panes.youtube);
        if (name === 'pagewatch') renderWatch(panes.pagewatch);
        if (name === 'copy') renderCopy(panes.copy);
        if (name === 'tv') renderTv(panes.tv);
        if (name === 'account') renderAccount(panes.account);
        try { history.replaceState(null, '', `#${name}`); } catch (e) { /* 무시 */ }
    }
    tabs.addEventListener('click', (e) => { const b = e.target.closest('[data-tab]'); if (b) showTab(b.dataset.tab); });

    // ── 텔레그램 계정 ──
    async function renderAccount(pane) {
        clear(pane).appendChild(loading());
        let d;
        try { d = await api('api/tgup'); } catch (e) { clear(pane).appendChild(h('p', { class: 'muted error', text: e.message })); return; }
        const a = d.account || {};
        const apiId = h('input', { class: 'input', inputmode: 'numeric', value: a.api_id || '', placeholder: '12345678', disabled: a.from_env });
        const apiHash = h('input', { class: 'input', type: 'password', placeholder: a.has_hash ? '저장됨 (바꿀 때만 입력)' : '0123456789abcdef…', disabled: a.from_env, autocomplete: 'off' });
        const saveApi = h('button', { class: 'btn', disabled: a.from_env, on: { click: async () => {
            try { await post('api/tgup/account', { action: 'save_api', api_id: apiId.value.trim(), api_hash: apiHash.value.trim() }); toast('저장했습니다.', 'success'); renderAccount(pane); }
            catch (e) { toast(e.message, 'error', 6000); }
        } } }, icon('check'), ' API 저장');
        const apiCard = h('div', { class: 'src-card' },
            h('h3', { class: 'pane-title' }, icon('key'), ' Telegram API'),
            h('p', { class: 'field-hint', text: 'my.telegram.org에 로그인 > API development tools에서 앱을 만들면 나오는 api_id와 api_hash입니다. '
                + (a.from_env ? '.env의 TGUP_API_ID / TGUP_API_HASH로 정해져 있어 여기서는 바꿀 수 없습니다.' : '화면에서 넣으면 data/tgup/settings.json에 저장됩니다.') }),
            h('div', { class: 'row-2' }, field('API ID', apiId), field('API Hash', apiHash)),
            h('div', { class: 'toolbar' }, saveApi));
        const accounts = d.accounts && d.accounts.length ? d.accounts : [{ ...a, id: 'tg' }];
        const cards = accounts.map((acc, n) => accountCard(acc, n, pane, accounts.length));
        const add = h('button', { class: 'btn', type: 'button', on: { click: async () => {
            const name = prompt('새 텔레그램 계정의 이름 (구분용, 비워도 됨)', '');
            if (name === null) return;
            try { await post('api/tgup/account', { action: 'add', name }); toast('계정을 더했습니다. 그 카드에서 로그인하세요.', 'success'); renderAccount(pane); }
            catch (e) { toast(e.message, 'error'); }
        } } }, icon('plus'), ' 텔레그램 계정 더하기');
        const intro = h('p', { class: 'field-hint', text: '텔레그램 계정을 여러 개 넣을 수 있습니다. 규칙마다 올릴 계정을 고르고, 계정마다 따로 동시에 올립니다 '
            + '(같은 계정은 차례로, 한 계정이 요청 제한에 걸려도 다른 계정은 계속). 위의 API ID/Hash는 모든 계정이 같이 씁니다. '
            + '같은 채널로는 동시에 올리지 않고 다른 채널의 것을 먼저 올립니다 - 그래도 같은 채널이면 연결 경로가 다른 계정(직접 하나 + 프록시를 쓰는 계정)만 같이 올립니다.' });
        clear(pane).append(apiCard, intro, ...cards, h('div', { class: 'toolbar' }, add));
    }

    // 계정 하나의 카드 (로그인 / 로그인된 계정 / 이름 바꾸기 / 빼기)
    function accountCard(a, n, pane, count) {
        const say = (body) => post('api/tgup/account', { ...body, account: a.id });
        const title = a.title || a.label || a.name || (n === 0 ? '첫 계정' : a.id);
        const rename = h('button', { class: 'btn btn-sm', type: 'button', title: '구분용 이름', on: { click: async () => {
            const name = prompt('이 계정의 이름 (구분용)', a.label || '');
            if (name === null) return;
            try { await say({ action: 'rename', name }); renderAccount(pane); } catch (e) { toast(e.message, 'error'); }
        } } }, icon('pen'));
        const proxyBtn = h('button', { class: 'btn btn-sm', type: 'button', title: '이 계정의 프록시 (같은 채널로 두 계정이 같이 올릴 때 두 번째 경로)', on: { click: async () => {
            const v = prompt('이 계정이 텔레그램에 붙을 프록시 (비우면 직접 연결)\n'
                + 'socks5://호스트:포트 · socks5://아이디:비밀번호@호스트:포트 · http://호스트:포트 · mtproxy://시크릿@호스트:포트', '');
            if (v === null) return;
            try { await say({ action: 'proxy', proxy: v.trim() }); toast(v.trim() ? '프록시를 저장했습니다 (다음 연결부터).' : '직접 연결로 바꿨습니다.', 'success'); renderAccount(pane); }
            catch (e) { toast(e.message, 'error', 6000); }
        } } }, icon('route'), a.proxy ? ' 프록시' : ' 직접');
        const remove = n === 0 ? null : h('button', { class: 'btn btn-sm danger', type: 'button', title: '이 계정 빼기', on: { click: async () => {
            if (!confirm(`"${title}" 계정을 뺄까요? (로그인돼 있으면 로그아웃하고 세션을 지웁니다. 이 계정으로 올리는 규칙이 있으면 못 뺍니다)`)) return;
            try { await say({ action: 'remove' }); toast('계정을 뺐습니다.', 'success'); renderAccount(pane); } catch (e) { toast(e.message, 'error', 6000); }
        } } }, icon('trash'));
        const box = h('div', { class: 'src-card tg-account' },
            h('div', { class: 'toolbar' }, h('h3', { class: 'pane-title', style: 'flex:1' }, h('i', { class: 'fa-brands fa-telegram' }),
                ` ${count > 1 ? `계정 ${n + 1}: ` : ''}${title}`), proxyBtn, rename, remove),
            h('p', { class: 'field-hint', text: a.proxy ? `연결: 프록시 ${a.proxy}` : '연결: 직접 (프록시 없음)' }));
        if (a.offline) box.appendChild(h('p', { class: 'muted error', text: `⚠️ ${a.error || '텔레그램에 연결하지 못했습니다'} - 로그인(세션)은 그대로입니다. 잠시 뒤 다시 확인합니다.` }));
        if (!a.telethon) box.appendChild(h('p', { class: 'muted error', text: '서버에 telethon이 없습니다: pip install -r requirements.txt 후 다시 시작하세요.' }));
        else if (a.authorized === null) { /* 텔레그램에 못 닿아 로그인 여부를 아직 모름 - 로그인 화면을 띄우지 않는다 */ }
        else if (a.authorized) {
            box.append(h('p', {}, h('span', { class: 'ok', text: `✓ ${a.name || '로그인됨'}` }), h('span', { class: 'muted', text: ` ${a.phone || ''}${a.premium ? ' · 프리미엄 (4GB까지)' : ' · 일반 계정 (2GB까지)'}` })),
                a.fast_crypto ? null : h('p', { class: 'field-hint', text: 'cryptg가 없어 올리기가 느릴 수 있습니다: pip install cryptg' }),
                h('div', { class: 'toolbar' }, h('button', { class: 'btn danger', on: { click: async () => {
                    if (!confirm('이 계정을 텔레그램에서 로그아웃할까요? (이 계정으로 올리는 규칙이 멈춥니다)')) return;
                    try { await say({ action: 'logout' }); renderAccount(pane); } catch (e) { toast(e.message, 'error'); }
                } } }, icon('right-from-bracket'), ' 로그아웃')));
        } else {
            const phone = h('input', { class: 'input', type: 'tel', value: a.phone || '', placeholder: '+821012345678' });
            const code = h('input', { class: 'input', inputmode: 'numeric', placeholder: '텔레그램 앱으로 온 숫자', autocomplete: 'one-time-code' });
            const pw = h('input', { class: 'input', type: 'password', placeholder: '2단계 인증 비밀번호', autocomplete: 'current-password' });
            const pwField = field('2단계 인증 비밀번호', pw);
            pwField.classList.add('hidden');
            const send = h('button', { class: 'btn', on: { click: async () => {
                send.disabled = true;
                try { await say({ action: 'send_code', phone: phone.value.trim() }); toast('인증 코드를 보냈습니다. 텔레그램 앱을 보세요.', 'success'); code.focus(); }
                catch (e) { toast(e.message, 'error', 6000); } finally { send.disabled = false; }
            } } }, icon('paper-plane'), ' 인증 코드 받기');
            const login = h('button', { class: 'btn btn-accent', on: { click: async () => {
                login.disabled = true;
                try {
                    const r = await say({ action: 'sign_in', code: code.value.trim(), password: pw.value });
                    if (r.password_required) { pwField.classList.remove('hidden'); pw.focus(); toast('2단계 인증 비밀번호를 넣어 주세요.'); }
                    else if (r.authorized) { toast('로그인했습니다.', 'success'); renderAccount(pane); }
                } catch (e) { toast(e.message, 'error', 6000); } finally { login.disabled = false; }
            } } }, icon('right-to-bracket'), ' 로그인');
            box.append(a.error ? h('p', { class: 'muted error', text: a.error }) : null,
                h('p', { class: 'field-hint', text: '봇이 아니라 내 계정으로 올립니다 (한 파일 2GB, 프리미엄은 4GB). 올릴 채널에 글을 쓸 수 있어야 합니다.' }),
                h('div', { class: 'tg-login' }, field('전화번호 (국가번호 포함)', phone), send),
                h('div', { class: 'tg-login' }, field('인증 코드', code), pwField, login));
        }
        return box;
    }

    // ── 유튜브 보내기 ──
    // 유튜브 규칙(규칙 탭에서 "유튜브 링크")을 고르고 영상·재생목록 링크를 붙여 넣으면 진행 목록 끝에 들어간다 (받기·올리기는 뒤에서)
    const YT_CAPTION = '{name}\n\n📺 {uploader} · {date}\n🔗 {url}\n\n{summary}';
    const TV_CAPTION = '{name}\n\n📺 {channel} · {date} {time}\n\n{summary}';
    const ytState = { rule: '' };
    async function renderYoutube(pane) {
        clear(pane).appendChild(loading());
        let st;
        try { st = await api('api/tgup'); } catch (e) { clear(pane).append(h('p', { class: 'muted error', text: e.message })); return; }
        const rules = (st.settings.rules || []).filter((r) => r.media === 'youtube');
        clear(pane);
        if (!st.ytdlp) pane.append(h('p', { class: 'muted error', text: '서버에 yt-dlp가 없습니다 - 설치 폴더에서 venv/bin/pip install yt-dlp 후 다시 시작하세요 (또는 [설정 > 정보 > 지금 업데이트]).' }));
        pane.append(ytCookieBox(st.yt_cookies || {}));
        if (!rules.length) {
            pane.append(h('p', { class: 'muted', text: '유튜브 규칙이 없습니다. [규칙] 탭에서 [규칙 더하기] → 종류 "유튜브·X 링크"를 고르고 올릴 텔레그램 채널을 정해 저장해 주세요.' }));
            return;
        }
        if (!rules.some((r) => r.id === ytState.rule)) ytState.rule = rules[0].id;
        const ruleSel = h('select', { class: 'select' }, rules.map((r) => h('option', {
            value: r.id, selected: r.id === ytState.rule, text: `▶ 유튜브·X → ${r.channel_title || r.channel}${r.enabled ? '' : ' (꺼짐)'}` })));
        ruleSel.addEventListener('change', () => { ytState.rule = ruleSel.value; });
        const urlsIn = h('textarea', { class: 'input', rows: '5', spellcheck: false,
            placeholder: 'https://www.youtube.com/watch?v=...\nhttps://youtu.be/...\nhttps://www.youtube.com/playlist?list=... (재생목록은 안의 영상 모두)\nhttps://x.com/계정/status/... (X 게시물의 영상, 여러 개면 끝에 /video/2처럼 번호)\nhttps://video.twimg.com/.../영상.mp4 (X 영상 파일 주소)' });
        const againIn = h('input', { type: 'checkbox' });
        const sendBtn = h('button', { class: 'btn btn-accent' }, icon('paper-plane'), ' 받아서 올리기');
        sendBtn.addEventListener('click', async () => {
            if (!urlsIn.value.trim()) { toast('유튜브나 X 링크를 넣어 주세요.', 'error'); return; }
            sendBtn.disabled = true;
            try {
                const r = await post('api/tgup/youtube', { rule: ruleSel.value, urls: urlsIn.value, again: againIn.checked });
                toast(r.count ? `${r.count}개를 진행 목록에 넣었습니다${r.already ? ` (이미 있던 ${r.already}개 빼고)` : ''}.` : '이미 진행 목록에 있습니다.', 'success');
                urlsIn.value = '';
                if (r.count) showTab('status');
            } catch (e) { toast(e.message, 'error', 6000); } finally { sendBtn.disabled = false; }
        });
        pane.append(h('div', { class: 'mirror-rule' },
            field('규칙 (올릴 텔레그램 채널)', ruleSel),
            field('유튜브·X 링크 (한 줄에 하나, 여러 개 가능)', urlsIn),
            h('div', { class: 'toolbar' }, h('label', { class: 'check', title: '같은 영상(파일 이름)을 이 채널에 이미 올렸어도 다시 올립니다' }, againIn, ' 이미 올린 영상도 다시 올리기'), sendBtn),
            h('p', { class: 'field-hint', text: '진행 목록 끝에 들어가 차례가 되면 받고(규칙의 화질 이하) 올립니다 - 텔레그램에서 바로 재생되는 mp4로, 크면 나눠서. '
                + 'X 게시물은 글 첫 줄이 {name}, 작성자(@아이디)가 {uploader}, 글 전체가 {summary}입니다 - 로그인해야 보이는 게시물(민감한 내용·비공개 계정)은 받지 못합니다. video.twimg.com 영상 파일 주소는 글이 없어 "X 영상 <번호>"로 올라갑니다. '
                + '캡션 틀은 규칙에서 바꿉니다 ({name} 제목 · {uploader} 채널 · {date} · {url} · {summary} 설명). 저작권이 있는 영상은 권리자가 허락한 범위에서만 올려 주세요.' })));
    }

    // ── TV 녹화 (tgup/tvrec.py) ──
    // IPTV(M3U) 채널을 편성표(XMLTV)를 보며 녹화 (예약·지금 녹화·매회 녹화) -> 다 녹화하면 고른 "TV 녹화" 규칙의 채널에 올림
    const tvState = { ch: '', guide: null, timer: 0, rule: '' };
    const pad2 = (n) => String(n).padStart(2, '0');
    const fmtHM = (t) => { const d = new Date(t * 1000); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
    const fmtDay = (t) => { const d = new Date(t * 1000); return `${d.getMonth() + 1}/${d.getDate()} ${'일월화수목금토'[d.getDay()]}`; };
    const TV_STATUS = { scheduled: '예약', recording: '녹화 중', done: '다 녹화함', failed: '실패' };
    async function renderTv(pane, refresh = false) {
        clearTimeout(tvState.timer);
        if (!pane.firstChild || refresh) clear(pane).appendChild(loading());
        let st;
        try { st = await api('api/tgup/tv'); } catch (e) { clear(pane).append(h('p', { class: 'muted error', text: e.message })); return; }
        const s = st.settings;
        const rules = st.rules || [];
        const ruleOpts = (sel, withDefault) => [
            withDefault ? h('option', { value: '__default', text: '기본 (설정의 규칙)', selected: sel === '__default' }) : null,
            h('option', { value: '', text: '올리지 않음 (서버에 남기기)', selected: sel === '' }),
            ...rules.map((r) => h('option', { value: r.id, selected: r.id === sel, text: `📺 → ${r.name}${r.enabled ? '' : ' (꺼짐)'}` }))];
        const ruleName = (id) => (id ? ((rules.find((r) => r.id === id) || {}).name || '(지운 규칙)') : '올리지 않음');
        clear(pane);
        if (!st.ffmpeg) pane.append(h('p', { class: 'muted error', text: '서버에 ffmpeg가 없어 녹화할 수 없습니다.' }));
        if (!rules.length) pane.append(h('p', { class: 'muted', text: '텔레그램으로 올리려면 [규칙] 탭에서 [규칙 추가] → 종류 "TV 녹화 (녹화한 것 올리기)"를 고르고 올릴 채널을 정해 저장해 주세요. 규칙 없이 녹화한 것은 서버(data/tgup/tv/recordings)에 남습니다.' }));

        // 녹화 목록
        const recBox = h('div', { class: 'send-list tv-recs' });
        const act = async (body, msg) => {
            try { await post('api/tgup/tv/action', body); if (msg) toast(msg, 'success'); renderTv(pane); } catch (e) { toast(e.message, 'error', 6000); }
        };
        (st.recs || []).forEach((r) => {
            const chipCls = r.status === 'recording' ? 'chip chip-rec' : r.status === 'done' ? 'chip chip-ok' : 'chip';
            const acts = h('div', { class: 'tv-rec-acts' });
            if (r.status === 'recording') acts.append(h('button', { class: 'btn btn-sm', on: { click: () => act({ id: r.id, action: 'stop' }, '녹화를 멈췄습니다.') } }, icon('stop'), ' 멈추기'));
            if (r.status === 'scheduled') {
                const sel = h('select', { class: 'select select-sm', title: '다 녹화하면 올릴 규칙' }, ruleOpts(r.rule || ''));
                sel.addEventListener('change', () => act({ id: r.id, action: 'rule', rule: sel.value }));
                acts.append(sel);
            }
            if (r.status === 'done' && !r.queued && r.file && rules.length) {
                const sel = h('select', { class: 'select select-sm' }, rules.map((x) => h('option', { value: x.id, text: `📺 → ${x.name}` })));
                acts.append(sel, h('button', { class: 'btn btn-sm', on: { click: () => act({ id: r.id, action: 'upload', rule: sel.value }, '진행 목록에 넣었습니다.') } }, icon('paper-plane'), ' 올리기'));
            }
            acts.append(h('button', { class: 'btn btn-sm', title: r.status === 'scheduled' ? '예약 취소' : '목록에서 지우기 (올리지 않은 녹화 파일도 지움)', on: { click: () => {
                if (r.status !== 'scheduled' && !confirm(`"${r.title}"을(를) 지울까요?${r.file && !r.queued ? ' 녹화 파일도 지웁니다.' : ''}`)) return;
                act({ id: r.id, action: 'delete' });
            } } }, icon(r.status === 'scheduled' ? 'xmark' : 'trash')));
            const info = [`${fmtDay(r.start)} ${fmtHM(r.start)}~${fmtHM(r.end)}`, r.ch_name,
                r.size ? fmtB(r.size) : '', r.status === 'recording' && r.connected === false ? '연결 끊김 - 다시 붙는 중' : '',
                r.queued ? `올리기로 넘김 → ${ruleName(r.rule)}` : (r.status === 'done' ? (r.file ? '서버에 남음' : '') : `올릴 곳: ${ruleName(r.rule)}`),
                r.series ? '매회 녹화' : ''].filter(Boolean).join(' · ');
            recBox.append(h('div', { class: 'send-row' }, h('span', { class: chipCls, text: TV_STATUS[r.status] || r.status }),
                h('span', { class: 'send-name' }, h('b', { text: r.title }), h('br'), h('span', { class: 'muted', text: info }),
                    r.error ? h('span', { class: 'muted error', text: ` · ${r.error}` }) : null), acts));
        });
        if (!(st.recs || []).length) recBox.append(h('p', { class: 'muted', style: { padding: '0.7rem' }, text: '녹화가 없습니다. 아래 편성표에서 프로그램을 골라 예약하세요.' }));

        // 매회 녹화
        const serBox = h('div', { class: 'send-list' });
        (st.series || []).forEach((x) => serBox.append(h('div', { class: 'send-row', style: { cursor: 'default' } }, icon('repeat'),
            h('span', { class: 'send-name' }, h('b', { text: x.keyword }), h('span', { class: 'muted', text: ` · ${x.ch_name} · 올릴 곳: ${ruleName(x.rule)}` })),
            h('button', { class: 'btn btn-sm', title: '매회 녹화 지우기 (예약된 회차도 취소)', on: { click: async () => {
                if (!confirm(`매회 녹화 "${x.keyword}"를 지울까요?`)) return;
                try { await post('api/tgup/tv/series', { id: x.id, delete: true }); renderTv(pane); } catch (e) { toast(e.message, 'error'); }
            } } }, icon('trash')))));

        // 편성표
        const guideBox = h('div', { class: 'tv-wrap' }, loading());
        const recRule = h('select', { class: 'select', title: '새로 예약할 때 다 녹화하면 올릴 규칙' }, ruleOpts(tvState.rule || '__default', true));
        recRule.addEventListener('change', () => { tvState.rule = recRule.value; });
        const drawGuide = (g) => {
            clear(guideBox);
            const chans = g.channels || [];
            if (!chans.length) {
                guideBox.append(h('p', { class: 'muted', text: s.m3u || s.m3u_text ? '채널이 없습니다 - M3U 주소를 확인해 주세요.' : '아래 [녹화 설정]에 M3U(채널 목록) 주소를 넣어 주세요.' }));
                return;
            }
            if (!chans.some((c) => c.id === tvState.ch)) tvState.ch = chans[0].id;
            const chList = h('div', { class: 'send-list tv-chs' });
            const progBox = h('div', { class: 'send-list tv-progs' });
            const ruleArg = () => (recRule.value === '__default' ? undefined : recRule.value);
            // 매회 녹화: 제목은 회차 표시((9회)·9화·E09 등)를 빼고 견준다 - "… (자막) (9회)"로 넣어도 "… (자막)"·"… (10회)" 모두 녹화
            const addSeries = async (c, title) => {
                const kw = prompt('매회 녹화할 프로그램 제목 (이 글자가 들어간 프로그램을 녹화 - 회차 표시는 빼고 봅니다)', title || '');
                if (!kw || !kw.trim()) return;
                try {
                    const r = await post('api/tgup/tv/series', { ch_id: c.id, keyword: kw.trim(), rule: ruleArg() });
                    toast(`매회 녹화를 더했습니다${r.added ? `: "${r.added.keyword}"` : ''} (회차 표시는 빼고 봅니다).`, 'success');
                    renderTv(pane);
                } catch (e) { toast(e.message, 'error', 6000); }
            };
            const drawProgs = () => {
                const c = chans.find((x) => x.id === tvState.ch);
                chList.querySelectorAll('.tv-ch').forEach((b) => b.classList.toggle('is-on', b.dataset.id === tvState.ch));
                clear(progBox);
                const now = Date.now() / 1000;
                progBox.append(h('div', { class: 'send-row', style: { cursor: 'default' } },
                    h('span', { class: 'send-name' }, h('b', { text: c.name }), c.mcast ? h('span', { class: 'muted', text: ' · 멀티캐스트' }) : null,
                        c.alts ? h('span', { class: 'muted', text: ` · 예비 주소 ${c.alts}개` }) : null),
                    h('button', { class: 'btn btn-sm btn-accent', title: '지금 프로그램 끝까지 (편성표가 없으면 설정의 [지금 녹화 시간])', on: { click: async () => {
                        try { await post('api/tgup/tv/rec', { ch_id: c.id, now: true, rule: ruleArg() }); toast('녹화를 시작했습니다.', 'success'); renderTv(pane); }
                        catch (e) { toast(e.message, 'error', 6000); }
                    } } }, icon('circle', 'tv-dot'), ' 지금 녹화'),
                    h('button', { class: 'btn btn-sm', title: '제목에 이 글자가 들어간 프로그램을 이 채널에서 할 때마다 녹화', on: { click: () => {
                        const live = c.programmes.find((p) => p.start <= Date.now() / 1000 && Date.now() / 1000 < p.end);
                        addSeries(c, live ? live.title : '');
                    } } }, icon('repeat'), ' 매회 녹화')));
                if (!c.programmes.length) progBox.append(h('p', { class: 'muted', style: { padding: '0.7rem' }, text: '이 채널의 편성표가 없습니다 ([지금 녹화]는 됩니다 - 편성표 주소를 넣으면 예약도).' }));
                let day = '';
                c.programmes.forEach((p) => {
                    const dd = fmtDay(p.start);
                    if (dd !== day) { day = dd; progBox.append(h('div', { class: 'send-row', style: { cursor: 'default', fontWeight: 600 } }, dd)); }
                    const booked = (st.recs || []).some((r) => r.ch_id === c.id && ['scheduled', 'recording'].includes(r.status)
                        && (r.start === p.start || (r.now && r.start < p.end && r.end > p.start + 60)));   // (지금 녹화는 그 프로그램을 덮으면)
                    const live = p.start <= now && now < p.end;
                    progBox.append(h('div', { class: `send-row tv-prog${live ? ' is-now' : ''}`, title: p.desc || '' },
                        h('span', { class: 'tv-time', text: `${fmtHM(p.start)}~${fmtHM(p.end)}` }),
                        h('span', { class: 'send-name', text: p.title }),
                        h('button', { class: 'btn btn-sm', title: '이 프로그램을 매회 녹화 (회차 표시는 빼고 제목으로)', on: { click: () => addSeries(c, p.title) } }, icon('repeat')),
                        booked ? h('span', { class: 'chip chip-rec', text: '녹화' })
                            : h('button', { class: 'btn btn-sm', title: live ? '지금 하는 프로그램 - 끝날 때까지 녹화' : '녹화 예약', on: { click: async () => {
                                try {
                                    await post('api/tgup/tv/rec', live ? { ch_id: c.id, now: true, title: p.title, end: p.end, rule: ruleArg() }
                                        : { ch_id: c.id, title: p.title, start: p.start, end: p.end, desc: p.desc, rule: ruleArg() });
                                    toast(live ? '녹화를 시작했습니다.' : '예약했습니다.', 'success'); renderTv(pane);
                                } catch (e) { toast(e.message, 'error', 6000); }
                            } } }, icon(live ? 'circle' : 'clock'), live ? ' 녹화' : ' 예약')));
                });
            };
            chans.forEach((c) => chList.append(h('button', { type: 'button', class: 'send-row tv-ch', dataset: { id: c.id },
                on: { click: () => { tvState.ch = c.id; drawProgs(); } } },
                c.logo ? h('img', { src: c.logo, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' }) : icon('tv'),
                h('span', { class: 'send-name', text: `${c.chno ? `${c.chno} ` : ''}${c.name}` }))));
            guideBox.append(chList, progBox);
            drawProgs();
            const errs = [...(g.errors || []), ...(g.epg_errors || [])];
            if (errs.length) guideBox.append(h('p', { class: 'muted error', style: { gridColumn: '1 / -1' }, text: `불러오지 못한 주소: ${errs.join(' / ')}` }));
        };
        const loadGuide = async (force) => {
            if (tvState.guide && !force) { drawGuide(tvState.guide); return; }
            clear(guideBox).append(loading());
            try { tvState.guide = await api(`api/tgup/tv/guide${force ? '?refresh=1' : ''}`); drawGuide(tvState.guide); }
            catch (e) { clear(guideBox).append(h('p', { class: 'muted error', text: e.message })); }
        };

        // 설정
        const m3uIn = h('textarea', { class: 'input', rows: '3', spellcheck: false, value: s.m3u, placeholder: 'https://…/channels.m3u\nKBS1 | udp://@239.1.1.1:1234 (이름 | 방송 주소도 됨)' });
        const m3uText = h('textarea', { class: 'input', rows: '3', spellcheck: false, value: s.m3u_text, placeholder: '#EXTM3U\n#EXTINF:-1 tvg-id="KBS1.kr",KBS1\nrtp://@239.1.1.1:5000' });
        const epgIn = h('textarea', { class: 'input', rows: '2', spellcheck: false, value: s.epg, placeholder: 'https://…/epg.xml.gz' });
        const ifaceIn = h('input', { class: 'input', value: s.iface, placeholder: '비우면 기본 (예: 192.168.0.20)' });
        const defRule = h('select', { class: 'select' }, ruleOpts(s.rule));
        const num = (v, min, max) => h('input', { class: 'input', type: 'number', min: String(min), max: String(max), value: String(v), style: { width: '6rem' } });
        const padB = num(s.pad_before, 0, 30), padA = num(s.pad_after, 0, 120), nowMin = num(s.now_min, 5, 720);
        const keepIn = h('input', { type: 'checkbox', checked: !!s.keep_after_upload });
        const builtinIn = h('input', { type: 'checkbox', checked: !!s.epg_builtin });
        const saveBtn = h('button', { class: 'btn btn-accent' }, icon('check'), ' 설정 저장');
        saveBtn.addEventListener('click', async () => {
            saveBtn.disabled = true;
            try {
                await post('api/tgup/tv/settings', { m3u: m3uIn.value, m3u_text: m3uText.value, epg: epgIn.value, iface: ifaceIn.value.trim(), rule: defRule.value,
                    pad_before: Number(padB.value), pad_after: Number(padA.value), now_min: Number(nowMin.value), keep_after_upload: keepIn.checked, epg_builtin: builtinIn.checked });
                toast('저장했습니다.', 'success');
                tvState.guide = null;
                renderTv(pane, true);
            } catch (e) { toast(e.message, 'error', 6000); } finally { saveBtn.disabled = false; }
        });
        const epgBox = h('div');
        const setCard = h('details', { class: 'src-card', open: !(s.m3u || s.m3u_text) },
            h('summary', { class: 'pane-title', style: { cursor: 'pointer' } }, icon('gear'), ' 녹화 설정'),
            field('M3U 채널 목록 주소 (한 줄에 하나)', m3uIn, 'IPTV M3U 주소, 방송 주소(http·HLS·udp:// · rtp:// 멀티캐스트), 또는 이 서버의 파일 경로. "이름 | 주소"로 이름을 붙일 수 있습니다.'),
            field('M3U 붙여 넣기', m3uText),
            field('편성표 (XMLTV) 주소 (한 줄에 하나)', epgIn, '채널은 tvg-id → 표시 이름 → 채널 이름 순서로 짝짓습니다. .xml.gz도 됩니다.'),
            h('label', { class: 'check' }, builtinIn, ' 내장 EPG 사용 (아래 "내장 EPG"가 이 채널 이름으로 만든 편성표를 합침 - 편성표 주소가 없어도 됨)'),
            h('div', { class: 'row-2' }, field('멀티캐스트 받을 네트워크 카드 IP', ifaceIn, '멀티캐스트(udp:// · rtp://) 채널을 이 IP의 랜카드로 받습니다.'),
                field('다 녹화하면 올릴 규칙 (기본)', defRule, '예약마다 따로 고를 수 있습니다.')),
            h('div', { class: 'toolbar' }, h('span', { class: 'muted', text: '앞 여유' }), padB, h('span', { class: 'muted', text: '분 · 뒤 여유' }), padA,
                h('span', { class: 'muted', text: '분 · 편성표 없을 때 지금 녹화' }), nowMin, h('span', { class: 'muted', text: '분' })),
            h('label', { class: 'check' }, keepIn, ' 텔레그램에 올린 뒤에도 녹화 파일 남기기 (data/tgup/tv/rules)'),
            h('div', { class: 'toolbar' }, saveBtn));

        pane.append(
            h('div', { class: 'src-card' }, h('h3', { class: 'pane-title' }, icon('circle-dot'), ' 녹화'), recBox,
                (st.series || []).length ? h('h4', { text: '매회 녹화' }) : null, (st.series || []).length ? serBox : null),
            h('div', { class: 'src-card' },
                h('div', { class: 'toolbar' }, h('h3', { class: 'pane-title', style: { margin: 0 } }, icon('table-list'), ' 편성표'),
                    h('span', { class: 'muted', text: '새 녹화를 올릴 곳:' }), recRule,
                    h('button', { class: 'btn btn-sm', on: { click: () => loadGuide(true) } }, icon('rotate'), ' 새로 불러오기')),
                guideBox,
                h('p', { class: 'field-hint', text: '방송을 원본 그대로(-c copy) MPEG-TS로 녹화합니다. 끊기면 10초 뒤 다시 붙어 이어 녹화하고(예비 주소가 있으면 번갈아), 서버를 다시 켜도 남은 시간만큼 이어서 녹화합니다. '
                    + '다 녹화하면 고른 TV 녹화 규칙의 진행 목록에 들어가 규칙의 화질 이하 H.264/AAC mp4로 인코딩해 올립니다. 저작권이 있는 방송은 권리자가 허락한 범위에서만 올려 주세요.' })),
            setCard, epgBox);
        renderEpgMaker(epgBox);
        loadGuide(refresh);
        // 녹화 중·예약이 있으면 20초마다 목록 새로 (이 탭을 보고 있을 때만)
        if ((st.recs || []).some((r) => ['recording', 'scheduled'].includes(r.status))) {
            tvState.timer = setTimeout(() => { if (!pane.hidden) renderTvList(pane); }, 20000);
        }
    }
    // 내장 EPG (tgup/epgmaker.py - epg2xml): KT·LG·SK·다음·네이버·티빙·웨이브·SPOTV 편성표를 이 서버가 XMLTV로 만든다 (YMPlayer와 같음)
    async function renderEpgMaker(box) {
        const card = h('details', { class: 'src-card epg-maker' }, h('summary', { class: 'pane-title', style: { cursor: 'pointer' } }, icon('calendar-days'), ' 내장 EPG (epg2xml)'), loading());
        clear(box).appendChild(card);
        let d;
        try { d = await api('api/tgup/epg'); } catch (e) { card.lastChild.replaceWith(h('p', { class: 'muted error', text: e.message })); return; }
        card.lastChild.remove();
        const st = d.settings;
        card.open = tvState.epgOpen ?? (st.enabled && !(d.status || {}).at);
        card.addEventListener('toggle', () => { tvState.epgOpen = card.open; });
        const NAMES = { WAVVE: '웨이브', TVING: '티빙', SPOTV: 'SPOTV', KT: 'KT', LG: 'LG U+', SK: 'SK Btv', DAUM: '다음', NAVER: '네이버' };
        const onIn = h('input', { type: 'checkbox', checked: st.enabled });
        const modeIn = h('select', { class: 'select' }, [['match', 'TV 녹화 채널 이름에 맞는 채널만 (권장)'], ['all', '고른 제공자의 모든 채널 (오래 걸림)']]
            .map(([v, label]) => h('option', { value: v, text: label, selected: st.mode === v })));
        const provIns = d.providers.map((p) => [p, h('input', { type: 'checkbox', checked: st.providers.includes(p) })]);
        const cronIn = h('input', { class: 'input mono', value: st.cron || '0 4 * * *', placeholder: '0 4 * * *', spellcheck: false, list: 'epg-cron-presets' });
        const cronPresets = h('datalist', { id: 'epg-cron-presets' }, [['0 4 * * *', '매일 4시'], ['0 4,16 * * *', '매일 4시·16시'],
            ['0 */6 * * *', '6시간마다'], ['30 3 * * 1-5', '평일 3시 30분']].map(([v, label]) => h('option', { value: v, label })));
        const nextOut = h('div', { class: 'field-hint' });
        const proxyIn = h('input', { class: 'input', value: st.proxy || '', placeholder: '선택 - http://… 또는 socks5://… (해외 서버에서 웨이브가 막힐 때)', spellcheck: false });
        const timeoutIn = h('input', { class: 'input', type: 'number', min: '10', max: '360', step: '5', value: String(st.timeout ?? 60) });
        const body = () => ({ enabled: onIn.checked, mode: modeIn.value, providers: provIns.filter(([, c]) => c.checked).map(([p]) => p),
            cron: cronIn.value.trim(), timeout: Number(timeoutIn.value), proxy: proxyIn.value.trim() });
        const out = h('div', { class: 'epg-status' });
        const when = (t) => (t ? new Date(t * 1000).toLocaleString() : '');
        const showStatus = (x) => {
            const s = x.status || {};
            clear(nextOut).append((x.next_runs || []).length ? `다음: ${x.next_runs.map(when).join(' · ')}` : '');
            const rows = [];
            if (x.running) rows.push(h('p', { class: 'muted' }, icon('circle-notch', 'fa-spin'), ' 만드는 중...', ...(x.log || []).slice(-3).map((l) => h('div', { class: 'field-hint', text: l }))));
            if (s.at) rows.push(h('p', { class: 'epg-ok' }, icon('circle-check'), ` 마지막으로 만든 편성표: ${when(s.at)} · 채널 ${s.matched ?? '?'}개 · 프로그램 ${s.programmes ?? 0}개`));
            if (s.error) rows.push(h('p', { class: 'error' }, icon('circle-xmark'), ` ${when(s.finished)} 실패: ${s.error}`, ...(s.log || []).slice(-3).map((l) => h('div', { class: 'field-hint', text: l }))));
            if (s.unmatched && s.unmatched.length) rows.push(h('details', {}, h('summary', { text: `편성표를 못 찾은 채널 ${s.unmatched.length}개` }), h('p', { class: 'field-hint', text: s.unmatched.join(', ') })));
            if (!rows.length) rows.push(h('p', { class: 'muted', text: '아직 만든 편성표가 없습니다.' }));
            if (s.at && !x.builtin_on) rows.push(h('p', { class: 'field-hint', text: '⚠ 위 [녹화 설정]의 "내장 EPG 사용"을 켜야 TV 녹화 편성표에 합쳐집니다.' }));
            clear(out).append(...rows);
        };
        let poll = 0;
        const refresh = async () => {
            clearTimeout(poll);
            if (!card.isConnected) return;
            try { d = await api('api/tgup/epg'); } catch (e) { return; }
            showStatus(d);
            if (d.running) poll = setTimeout(refresh, 3000);
            else if (d.status && d.status.ok) tvState.guide = null;   // 새 편성표 - 다음에 TV 탭을 열 때 다시 읽음
        };
        const save = h('button', { class: 'btn btn-accent' }, icon('check'), ' 저장');
        const run = h('button', { class: 'btn' }, icon('rotate'), ' 지금 만들기');
        save.addEventListener('click', async () => {
            save.disabled = true;
            try { d = await post('api/tgup/epg/settings', body()); toast('내장 EPG 설정을 저장했습니다.', 'success'); showStatus(d); } catch (e) { toast(e.message, 'error', 6000); } finally { save.disabled = false; }
        });
        run.addEventListener('click', async () => {
            run.disabled = true;
            try {
                await post('api/tgup/epg/settings', body());
                d = await post('api/tgup/epg/run');
                showStatus(d);
                if (d.running) poll = setTimeout(refresh, 3000);
            } catch (e) { toast(e.message, 'error', 6000); } finally { run.disabled = false; }
        });
        card.append(
            h('p', { class: 'field-hint', text: 'KT·LG U+·SK Btv·다음·네이버·티빙·웨이브·SPOTV의 편성표를 이 서버가 받아 XMLTV로 만듭니다 (epg2xml, YMPlayer의 내장 EPG와 같음). '
                + '위 [녹화 설정]에서 "내장 EPG 사용"을 켜면 TV 녹화 채널 이름에 맞는 채널을 아래 순서(웨이브 → … → 네이버)로 찾아 편성표에 합칩니다. '
                + '정한 때(crontab)마다 새로 만들고, 다른 프로그램에서는 api/tgup/epg/xmltv.xml (로그인 필요)로 받을 수 있습니다.' }),
            h('label', { class: 'check' }, onIn, ' 켜기 (정한 때마다 자동으로 만들기)'),
            field('만들 채널', modeIn),
            field('만들 때 (crontab: 분 시 일 월 요일)', h('div', {}, cronIn, cronPresets, nextOut),
                '예: 0 4 * * * = 매일 4시 · 0 4,16 * * * = 매일 4시와 16시 · 0 */6 * * * = 6시간마다 · 30 3 * * 1-5 = 평일 3시 30분. 시각은 서버 TZ (없으면 한국 시간).'),
            field('시간 제한 (분)', timeoutIn, '편성표를 받는 데 이보다 오래 걸리면 멈추고 실패로 칩니다 (10~360분). 채널이 많거나 "모든 채널"이면 넉넉하게.'),
            field('편성표를 받을 곳 (위가 먼저)', h('div', { class: 'toolbar' },
                ...provIns.map(([p, c]) => h('label', { class: 'check' }, c, ` ${NAMES[p] || p}`)))),
            field('웨이브 프록시', proxyIn, '웨이브는 해외(오라클 등) 서버에서 막힙니다. 프록시가 없으면 웨이브를 끄세요.'),
            h('div', { class: 'toolbar' }, save, run), out);
        showStatus(d);
        if (d.running) poll = setTimeout(refresh, 3000);
    }
    // 녹화 목록만 새로 (편성표·설정 칸은 그대로 - 입력 중인 것을 지우지 않게)
    async function renderTvList(pane) {
        const card = pane.querySelector('.tv-recs');
        if (!card) return;
        const keepGuide = tvState.guide;
        const active = document.activeElement;
        if (active && pane.contains(active) && ['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName)) {
            tvState.timer = setTimeout(() => { if (!pane.hidden) renderTvList(pane); }, 20000);
            return;
        }
        tvState.guide = keepGuide;
        renderTv(pane);
    }

    // ── 페이지 감시 ──
    // 페이지를 정해 두면 서버가 주기마다(기본 10분) 읽어 새 X 영상(video.twimg.com mp4)만 그 규칙의 채널에 올린다 + 한 번만 찾기
    async function renderWatch(pane) {
        clear(pane).appendChild(loading());
        let st, ws;
        try { [st, ws] = await Promise.all([api('api/tgup'), api('api/tgup/watches')]); } catch (e) { clear(pane).append(h('p', { class: 'muted error', text: e.message })); return; }
        const rules = (st.settings.rules || []).filter((r) => r.media === 'youtube');
        clear(pane);
        if (!rules.length) {
            pane.append(h('p', { class: 'muted', text: '유튜브·X 규칙이 없습니다. [규칙] 탭에서 [규칙 더하기] → 종류 "유튜브·X 링크"를 고르고 올릴 텔레그램 채널을 정해 저장해 주세요.' }));
            return;
        }
        const ruleName = (id) => { const r = rules.find((x) => x.id === id); return r ? `${r.channel_title || r.channel}${r.enabled ? '' : ' (규칙 꺼짐)'}` : '(지워진 규칙)'; };
        const ruleSelect = (cur) => h('select', { class: 'select' }, rules.map((r) => h('option', { value: r.id, selected: r.id === cur, text: `▶ ${r.channel_title || r.channel}${r.enabled ? '' : ' (꺼짐)'}` })));
        const when = (t) => (t ? new Date(t * 1000).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '아직 안 함');
        const list = h('div', { class: 'watch-list' });

        function drawList(items) {
            clear(list);
            if (!items.length) { list.append(h('p', { class: 'muted', text: '감시하는 페이지가 없습니다. 아래에서 더해 주세요.' })); return; }
            items.forEach((w) => {
                const onBox = h('input', { type: 'checkbox', checked: !!w.enabled });
                onBox.addEventListener('change', async () => {
                    try { drawList((await post('api/tgup/watches', { action: 'save', watch: { ...w, enabled: onBox.checked } })).watches || []); } catch (e) { toast(e.message, 'error'); onBox.checked = !onBox.checked; }
                });
                const runBtn = h('button', { class: 'btn' }, icon('rotate'), ' 지금 확인');
                runBtn.addEventListener('click', async () => {
                    runBtn.disabled = true;
                    try {
                        const r = await post('api/tgup/watches', { action: 'run', id: w.id });
                        const x = r.watch || {};
                        toast(x.last_error ? x.last_error : x.last_new ? `새 영상 ${x.last_new}개를 진행 목록에 넣었습니다.` : '새 영상이 없습니다.', x.last_error ? 'error' : 'success', 6000);
                        drawList(r.watches || []);
                    } catch (e) { toast(e.message, 'error', 6000); } finally { runBtn.disabled = false; }
                });
                const editBtn = h('button', { class: 'btn' }, icon('pen'), ' 고치기');
                editBtn.addEventListener('click', () => fill(w));
                const delBtn = h('button', { class: 'icon-btn', title: '감시 지우기' }, icon('trash'));
                delBtn.addEventListener('click', async () => {
                    if (!confirm(`이 페이지 감시를 지울까요?\n${w.url}`)) return;
                    try { drawList((await post('api/tgup/watches', { action: 'delete', id: w.id })).watches || []); } catch (e) { toast(e.message, 'error'); }
                });
                const state = w.last_error ? h('span', { class: 'error', text: `⚠ ${w.last_error}` })
                    : h('span', { class: 'muted', text: w.last_at ? `마지막 확인 ${when(w.last_at)} · 새 영상 ${w.last_new || 0}개${w.note ? ` · ${w.note}` : ''} · 지금까지 본 영상 ${w.seen_count || 0}개` : '아직 확인하지 않았습니다' });
                list.append(h('div', { class: 'mirror-rule watch-item' },
                    h('div', { class: 'toolbar' }, h('label', { class: 'check', title: '켜 두면 주기마다 확인합니다' }, onBox, ' '),
                        h('a', { href: w.url, target: '_blank', rel: 'noopener noreferrer', class: 'watch-title', text: w.title || w.url, title: w.url })),
                    h('p', { class: 'muted', text: `→ ${ruleName(w.rule)} · ${w.every}분마다${w.existing ? '' : ' · 처음 있던 영상은 건너뜀'}` }),
                    h('p', {}, state),
                    h('div', { class: 'toolbar' }, runBtn, editBtn, delBtn)));
            });
        }

        // 더하기/고치기
        const editing = { id: '' };
        const urlIn = h('input', { class: 'input', type: 'url', placeholder: 'https://… (X 영상이 올라오는 페이지 주소)', spellcheck: false });
        const ruleSel = ruleSelect(rules[0].id);
        const everyIn = h('input', { class: 'input', type: 'number', min: '5', max: '1440', value: '10', style: { width: '7rem' } });
        const existIn = h('input', { type: 'checkbox', checked: true });
        const saveBtn = h('button', { class: 'btn btn-accent' }, icon('plus'), ' 감시 더하기');
        const cancelBtn = h('button', { class: 'btn hidden' }, '고치기 그만');
        function fill(w) {
            editing.id = w ? w.id : '';
            urlIn.value = w ? w.url : '';
            ruleSel.value = w ? w.rule : rules[0].id;
            everyIn.value = w ? w.every : 10;
            existIn.checked = w ? !!w.existing : true;
            saveBtn.lastChild.textContent = w ? ' 고친 것 저장' : ' 감시 더하기';
            cancelBtn.classList.toggle('hidden', !w);
            if (w) form.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
        cancelBtn.addEventListener('click', () => fill(null));
        saveBtn.addEventListener('click', async () => {
            if (!urlIn.value.trim()) { toast('페이지 주소를 넣어 주세요.', 'error'); return; }
            saveBtn.disabled = true;
            try {
                const cur = (ws.watches || []).find((x) => x.id === editing.id) || {};
                const r = await post('api/tgup/watches', { action: 'save', watch: { id: editing.id, url: urlIn.value.trim(), rule: ruleSel.value,
                    every: Number(everyIn.value) || 10, existing: existIn.checked, enabled: editing.id ? cur.enabled !== false : true } });
                ws.watches = r.watches || [];
                drawList(ws.watches);
                toast(editing.id ? '저장했습니다.' : '감시를 더했습니다 - 1분 안에 처음 확인합니다.', 'success');
                fill(null);
            } catch (e) { toast(e.message, 'error', 6000); } finally { saveBtn.disabled = false; }
        });
        const form = h('div', { class: 'mirror-rule' },
            h('h3', { text: '페이지 감시 더하기' }),
            field('페이지 주소', urlIn),
            field('올릴 채널 (유튜브·X 규칙)', ruleSel),
            field('확인 주기 (분)', everyIn, '5분부터. 페이지를 너무 자주 읽으면 사이트가 막을 수 있습니다.'),
            h('label', { class: 'check' }, existIn, ' 처음 확인 때 페이지에 이미 있는 영상도 올리기 (끄면 그 뒤 새로 올라온 것만)'),
            h('div', { class: 'toolbar' }, saveBtn, cancelBtn));

        pane.append(
            h('p', { class: 'field-hint', text: '정해 둔 페이지를 주기마다 읽어, 전에 본 적 없는 X 영상(video.twimg.com의 mp4)만 그 규칙의 텔레그램 채널에 올립니다. '
                + '같은 영상은 가장 큰 화질 하나, 이미 올린 영상은 다시 올리지 않습니다. 자동 올리기가 켜져 있는 동안 돌아갑니다. 저작권이 있는 영상은 권리자가 허락한 범위에서만 올려 주세요.' }),
            list, form);
        drawList(ws.watches || []);
        const onceSel = ruleSelect(rules[0].id);
        const onceAgain = h('input', { type: 'checkbox' });
        pane.append(pageGrabBox(onceSel, onceAgain, h('div', { class: 'toolbar' }, field('올릴 채널', onceSel),
            h('label', { class: 'check', title: '같은 영상(파일 이름)을 이 채널에 이미 올렸어도 다시 올립니다' }, onceAgain, ' 이미 올린 영상도 다시 올리기'))));
    }

    // 페이지에서 X 영상 찾기: 페이지 주소 -> 서버가 HTML에서 video.twimg.com mp4 주소를 뽑아 저장 -> 고른 것을 위 규칙의 채널로
    const pgState = { open: '' };
    function pageGrabBox(ruleSel, againIn, extra) {
        const box = h('div', { class: 'mirror-rule', id: 'pageGrab' });
        const urlIn = h('input', { class: 'input', type: 'url', placeholder: 'https://… (X 영상이 들어 있는 페이지 주소)', spellcheck: false });
        const findBtn = h('button', { class: 'btn btn-accent' }, icon('magnifying-glass'), ' 찾기');
        const result = h('div', { class: 'page-grab-result' });
        const recent = h('div', { class: 'page-grab-recent' });
        const short = (u) => { try { const p = new URL(u).pathname.split('/'); const res = p.find((x) => /^\d+x\d+$/.test(x)); return `${p.find((x) => /^\d{8,}$/.test(x)) || p[p.length - 1]}${res ? ` · ${res}` : ''}`; } catch (e) { return u; } };
        const when = (t) => new Date(t * 1000).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
        function showPage(page) {
            pgState.open = page.url;
            clear(result);
            const sent = new Set(page.sent || []);
            const checks = page.urls.map((u) => ({ u, box: h('input', { type: 'checkbox', checked: !sent.has(u) }) }));
            const allBox = h('input', { type: 'checkbox', checked: checks.every((c) => c.box.checked) });
            allBox.addEventListener('change', () => checks.forEach((c) => { c.box.checked = allBox.checked; }));
            const sendBtn = h('button', { class: 'btn btn-accent' }, icon('paper-plane'), ' 고른 영상 올리기');
            sendBtn.addEventListener('click', async () => {
                const urls = checks.filter((c) => c.box.checked).map((c) => c.u);
                if (!urls.length) { toast('올릴 영상을 골라 주세요.', 'error'); return; }
                sendBtn.disabled = true;
                try {
                    const r = await post('api/tgup/youtube', { rule: ruleSel.value, urls, again: againIn.checked });
                    const m = await post('api/tgup/pages', { action: 'mark', url: page.url, urls });
                    toast(r.count ? `${r.count}개를 진행 목록에 넣었습니다${r.already ? ` (이미 있던 ${r.already}개 빼고)` : ''}.` : '이미 진행 목록에 있습니다.', 'success');
                    drawRecent(m.pages || []);
                    const again = (m.pages || []).find((p) => p.url === page.url);
                    if (again) showPage(again);
                } catch (e) { toast(e.message, 'error', 6000); } finally { sendBtn.disabled = false; }
            });
            result.append(
                h('p', { class: 'muted' }, h('b', { text: page.title || page.url }), ` · 영상 ${page.urls.length}개 (같은 영상은 가장 큰 화질 하나) · ${when(page.at)}`),
                h('label', { class: 'check' }, allBox, ' 모두 고르기'),
                h('ul', { class: 'page-grab-list' }, checks.map((c) => h('li', {},
                    h('label', { class: 'check', title: c.u }, c.box, ` ${short(c.u)}`, sent.has(c.u) ? h('span', { class: 'muted', text: ' (보냄)' }) : null),
                    h('a', { href: c.u, target: '_blank', rel: 'noopener noreferrer', class: 'muted', title: '새 창에서 보기' }, ' ', icon('arrow-up-right-from-square'))))),
                h('div', { class: 'toolbar' }, sendBtn));
        }
        function drawRecent(pages) {
            clear(recent);
            if (!pages.length) return;
            recent.append(h('p', { class: 'field-label', text: '최근에 찾은 페이지' }), h('ul', { class: 'page-grab-list' }, pages.map((p) => {
                const del = h('button', { class: 'icon-btn', title: '기록 지우기' }, icon('trash'));
                del.addEventListener('click', async () => {
                    try {
                        const r = await post('api/tgup/pages', { action: 'delete', url: p.url });
                        if (pgState.open === p.url) clear(result);
                        drawRecent(r.pages || []);
                    } catch (e) { toast(e.message, 'error'); }
                });
                const open = h('a', { href: '#', text: p.title || p.url, title: p.url });
                open.addEventListener('click', (ev) => { ev.preventDefault(); urlIn.value = p.url; showPage(p); });
                return h('li', {}, open, h('span', { class: 'muted', text: ` · ${p.urls.length}개 · 보냄 ${(p.sent || []).length} · ${when(p.at)} ` }), del);
            })));
        }
        findBtn.addEventListener('click', async () => {
            if (!urlIn.value.trim()) { toast('페이지 주소를 넣어 주세요.', 'error'); return; }
            findBtn.disabled = true;
            try {
                const r = await post('api/tgup/pages', { action: 'grab', url: urlIn.value.trim() });
                showPage(r.page);
                drawRecent(r.pages || []);
            } catch (e) { toast(e.message, 'error', 6000); } finally { findBtn.disabled = false; }
        });
        urlIn.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); findBtn.click(); } });
        box.append(h('h3', { text: '한 번만 찾아 올리기' }),
            h('p', { class: 'field-hint', text: '페이지 주소를 넣으면 그 페이지에 들어 있는 X 영상 파일 주소(video.twimg.com의 mp4)를 찾아 저장합니다. '
                + '고른 영상만 아래 채널로 올립니다. 영상을 스크립트로 나중에 불러오는 페이지는 찾지 못할 수 있습니다.' }),
            extra || null,
            h('div', { class: 'toolbar' }, urlIn, findBtn), result, recent);
        api('api/tgup/pages').then((r) => {
            drawRecent(r.pages || []);
            const p = (r.pages || []).find((x) => x.url === pgState.open);
            if (p) { urlIn.value = p.url; showPage(p); }
        }).catch(() => {});
        return box;
    }

    // 유튜브 쿠키: "봇이 아닌지 로그인으로 확인" 요구로 못 받을 때 - cookies.txt(Netscape 형식)를 넣으면 yt-dlp가 씀. 내용은 다시 보여 주지 않음
    function ytCookieBox(ck) {
        const stateEl = h('p', { class: 'field-hint' });
        const sumEl = h('summary');
        const draw = (c) => {
            sumEl.textContent = `유튜브 쿠키 ${c.set ? '(넣어 둠)' : '(없음)'}`;
            stateEl.className = `field-hint${c.set ? '' : ' muted'}`;
            stateEl.textContent = c.source === 'env'
                ? (c.missing ? `.env의 YTDLP_COOKIES 경로(${c.path})에 파일이 없습니다.` : `.env의 YTDLP_COOKIES 파일을 씁니다 (${c.path}, ${new Date(c.updated * 1000).toLocaleString()} 수정).`)
                : c.set ? `✓ 쿠키를 넣어 두었습니다 (${new Date(c.updated * 1000).toLocaleString()} 저장).`
                    : '쿠키 없음 - 유튜브가 로그인(봇 확인)을 요구하면 받지 못합니다.';
            delBtn.classList.toggle('hidden', c.source !== 'upload');
        };
        const fileIn = h('input', { type: 'file', accept: '.txt,text/plain' });
        const textIn = h('textarea', { class: 'input', rows: '3', spellcheck: false, style: { width: '100%' }, placeholder: '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t…   (또는 위에서 파일 고르기)' });
        fileIn.addEventListener('change', async () => { const f = fileIn.files && fileIn.files[0]; if (f) textIn.value = await f.text(); });
        const saveBtn = h('button', { class: 'btn btn-sm btn-accent', type: 'button' }, icon('cookie-bite'), ' 쿠키 저장');
        const delBtn = h('button', { class: 'btn btn-sm', type: 'button' }, icon('trash'), ' 지우기');
        saveBtn.addEventListener('click', async () => {
            if (!textIn.value.trim()) { toast('cookies.txt 파일을 고르거나 내용을 붙여 넣어 주세요.', 'error'); return; }
            saveBtn.disabled = true;
            try {
                const r = await post('api/tgup/youtube_cookies', { text: textIn.value });
                textIn.value = ''; fileIn.value = '';
                draw(r.cookies);
                toast(`쿠키 ${r.rows}줄을 저장했습니다. 실패한 영상은 [받아서 올리기]로 다시 넣어 주세요.`, 'success', 6000);
            } catch (e) { toast(e.message, 'error', 8000); } finally { saveBtn.disabled = false; }
        });
        delBtn.addEventListener('click', async () => {
            try { const r = await post('api/tgup/youtube_cookies', { delete: true }); draw(r.cookies); toast('쿠키를 지웠습니다.'); }
            catch (e) { toast(e.message, 'error'); }
        });
        draw(ck);
        return h('details', { class: 'mirror-rule', open: !ck.set },
            sumEl,
            stateEl,
            h('div', { class: 'toolbar' }, fileIn),
            textIn,
            h('div', { class: 'toolbar' }, saveBtn, delBtn),
            h('p', { class: 'field-hint', text: '유튜브가 서버를 봇으로 보고 "로그인해서 확인"을 요구하면 쿠키가 있어야 받을 수 있습니다. '
                + '브라우저의 시크릿 창에서 유튜브 부계정으로 로그인한 뒤 확장 프로그램(예: Get cookies.txt LOCALLY)으로 youtube.com 쿠키를 cookies.txt로 내보내 넣고, 그 창은 닫으세요 '
                + '(본 계정은 제한될 수 있어 부계정을 권합니다). 쿠키는 이 서버에만 저장되고 화면에 다시 보이지 않습니다. 만료되면 실패 사유에 다시 알려 줍니다.' }));
    }

    // ── 채널 복사 ──
    // 다른 텔레그램 채널의 영상(메시지)을 내 채널로 한 번 옮긴다 (텔레그램 안에서 전달 - 받았다 다시 올리지 않음). 서버: tgup/chcopy.py
    const copyState = { account: '', srcSel: '', src: '', source: null, dst: '', kind: 'video', range: 'all', files: [], next: 0, picked: new Map(), q: '' };
    let copyTimer = null;
    const COPY_STATUS = { waiting: '기다림', running: '옮기는 중', flood: '요청 제한으로 쉬는 중', done: '끝', error: '실패', cancelled: '멈춤' };
    async function renderCopy(pane) {
        clearTimeout(copyTimer);
        clear(pane).appendChild(loading());
        let st, jobs;
        try { [st, jobs] = await Promise.all([api('api/tgup'), api('api/tgup/copy')]); } catch (e) { clear(pane).append(h('p', { class: 'muted error', text: e.message })); return; }
        const accs = (st.accounts || []).filter((a) => a.authorized);
        clear(pane);
        if (!accs.length) { pane.append(h('p', { class: 'muted', text: '로그인한 텔레그램 계정이 없습니다. [텔레그램 계정] 탭에서 먼저 로그인해 주세요.' })); return; }
        if (!accs.some((a) => a.id === copyState.account)) copyState.account = accs[0].id;
        const MANUAL = '__manual';
        const accSel = h('select', { class: 'select' }, accs.map((a) => h('option', { value: a.id, selected: a.id === copyState.account, text: a.title })));
        const srcSel = h('select', { class: 'select' }, h('option', { value: '', text: '불러오는 중...' }));
        const srcIn = h('input', { class: 'input', value: copyState.src, placeholder: '@채널이름 · https://t.me/채널이름 · t.me/c/… 링크' });
        const checkBtn = h('button', { class: 'btn' }, icon('magnifying-glass'), ' 확인');
        const manualBox = h('div', { class: 'toolbar' }, srcIn, checkBtn);
        const srcInfo = h('div', { class: 'field-hint' });
        const dstSel = h('select', { class: 'select' }, h('option', { value: '', text: '불러오는 중...' }));
        const kindSel = h('select', { class: 'select' }, [['video', '영상만'], ['media', '사진·영상·파일'], ['all', '모든 글 (글만 있는 것도)']].map(([v, t]) => h('option', { value: v, selected: v === copyState.kind, text: t })));
        const rangeSel = h('select', { class: 'select' }, [['all', '처음부터 전부'], ['recent', '최근 몇 개만'], ['pick', '파일 골라서 (파일 이름으로)']].map(([v, t]) => h('option', { value: v, selected: v === copyState.range, text: t })));
        const limitIn = h('input', { class: 'input', type: 'number', min: '1', value: '100', style: { maxWidth: '10em' } });
        const rangeBox = h('div', {});
        const dropAuthor = h('input', { type: 'checkbox', checked: true });
        const dropCap = h('input', { type: 'checkbox' });
        const startBtn = h('button', { class: 'btn btn-accent' }, icon('copy'), ' 복사 시작');
        const srcValue = () => (srcSel.value === MANUAL ? srcIn.value.trim() : srcSel.value);

        // ── 파일 골라서: 원본 채널의 파일 이름 목록 (새 것부터), 체크 · Shift+클릭으로 범위 ──
        const fileList = h('div', { class: 'send-list copy-files' });
        const pickInfo = h('div', { class: 'field-hint' });
        const qIn = h('input', { class: 'input', type: 'search', value: copyState.q, placeholder: '파일 이름으로 찾기' });
        const moreBtn = h('button', { class: 'btn btn-sm' }, icon('chevron-down'), ' 더 불러오기');
        let lastClick = null;
        const syncPick = () => {
            const ids = [...copyState.picked.keys()].sort((x, y) => x - y);
            clear(pickInfo);
            if (!ids.length) { pickInfo.append('고른 파일이 없습니다 - 체크하거나, 하나를 누른 뒤 Shift를 누른 채 다른 하나를 누르면 그 사이가 모두 골라집니다.'); return; }
            const first = copyState.picked.get(ids[0]); const last = copyState.picked.get(ids[ids.length - 1]);
            pickInfo.append(h('strong', { text: `${ids.length.toLocaleString()}개 고름` }), ids.length > 1 ? ` · ${first} ~ ${last}` : ` · ${first}`);
        };
        const drawFiles = () => {
            const q = copyState.q.trim().toLowerCase();
            const shown = copyState.files.filter((f) => !q || f.name.toLowerCase().includes(q));
            clear(fileList);
            if (!copyState.files.length) { fileList.append(h('p', { class: 'muted', text: copyState.loadingFiles ? '불러오는 중...' : '고를 파일이 없습니다.' })); }
            shown.forEach((f, i) => {
                const cb = h('input', { type: 'checkbox', checked: copyState.picked.has(f.id) });
                cb.addEventListener('click', (e) => {
                    const on = cb.checked;
                    if (e.shiftKey && lastClick !== null) {
                        const [x, y] = [Math.min(lastClick, i), Math.max(lastClick, i)];
                        shown.slice(x, y + 1).forEach((g) => { if (on) copyState.picked.set(g.id, g.name); else copyState.picked.delete(g.id); });
                        lastClick = i; drawFiles(); syncPick(); return;
                    }
                    if (on) copyState.picked.set(f.id, f.name); else copyState.picked.delete(f.id);
                    lastClick = i; syncPick();
                });
                // 미리보기 그림 (영상·파일의 텔레그램 미리보기, 사진은 작은 크기) - 화면에 보일 때만 받는다
                const thumb = f.thumb
                    ? h('img', { class: 'copy-thumb', loading: 'lazy', decoding: 'async', alt: '',
                        src: `api/tgup/copy/thumb?${new URLSearchParams({ account: accSel.value, src: srcValue(), id: f.id })}`,
                        on: { error: (e) => e.target.replaceWith(h('span', { class: 'copy-thumb copy-thumb-none' }, icon('image'))) } })
                    : h('span', { class: 'copy-thumb copy-thumb-none' }, icon('file'));
                fileList.append(h('label', { class: 'send-row' }, cb, thumb,
                    h('span', { class: 'send-name', text: f.name, title: `#${f.id}` }),
                    h('span', { class: 'muted', text: `${f.size ? fmtBytes(f.size) : ''}${f.date ? ` · ${new Date(f.date * 1000).toLocaleDateString()}` : ''}` })));
            });
            moreBtn.style.display = copyState.next ? '' : 'none';
        };
        async function loadFiles(more) {
            const src = srcValue();
            if (!src) { copyState.files = []; drawFiles(); return; }
            if (!more) { copyState.files = []; copyState.next = 0; copyState.picked.clear(); syncPick(); }
            copyState.loadingFiles = true; drawFiles(); moreBtn.disabled = true;
            try {
                const r = await post('api/tgup/copy', { action: 'files', account: accSel.value, src, kind: kindSel.value, offset_id: more ? copyState.next : 0 });
                copyState.files = copyState.files.concat(r.items || []); copyState.next = r.next || 0;
            } catch (e) { toast(e.message, 'error', 6000); } finally { copyState.loadingFiles = false; moreBtn.disabled = false; drawFiles(); }
        }
        qIn.addEventListener('input', () => { copyState.q = qIn.value; lastClick = null; drawFiles(); });
        moreBtn.addEventListener('click', () => loadFiles(true));
        const selAll = h('button', { class: 'btn btn-sm' }, icon('check'), ' 보이는 것 모두');
        selAll.addEventListener('click', () => { const q = copyState.q.trim().toLowerCase(); copyState.files.filter((f) => !q || f.name.toLowerCase().includes(q)).forEach((f) => copyState.picked.set(f.id, f.name)); drawFiles(); syncPick(); });
        const selNone = h('button', { class: 'btn btn-sm' }, icon('xmark'), ' 모두 풀기');
        selNone.addEventListener('click', () => { copyState.picked.clear(); drawFiles(); syncPick(); });

        const syncRange = () => {
            copyState.range = rangeSel.value;
            clear(rangeBox);
            if (rangeSel.value === 'recent') rangeBox.append(h('div', { class: 'toolbar' }, limitIn, h('span', { class: 'muted', text: '개 (고른 종류 기준, 오래된 것부터 옮김)' })));
            if (rangeSel.value === 'pick') {
                rangeBox.append(h('div', { class: 'toolbar' }, qIn, selAll, selNone), fileList, h('div', { class: 'toolbar' }, moreBtn), pickInfo);
                if (!copyState.files.length) loadFiles(false); else { drawFiles(); syncPick(); }
            }
        };
        rangeSel.addEventListener('change', syncRange);
        kindSel.addEventListener('change', () => { copyState.kind = kindSel.value; if (rangeSel.value === 'pick') loadFiles(false); });

        async function loadChannels() {
            clear(dstSel).append(h('option', { value: '', text: '불러오는 중...' }));
            clear(srcSel).append(h('option', { value: '', text: '불러오는 중...' }));
            let chs = [];
            try { chs = (await api(`api/tgup/channels?account=${encodeURIComponent(accSel.value)}`)).channels || []; } catch (e) {
                clear(dstSel).append(h('option', { value: '', text: e.message }));
            }
            const label = (c) => `${c.title}${c.username ? ` (@${c.username})` : ''}${c.kind === 'group' ? ' · 그룹' : ''}`;
            const posts = chs.filter((c) => c.can_post);
            clear(dstSel).append(h('option', { value: '', text: posts.length ? '올릴 채널을 고르세요' : '글을 올릴 수 있는 채널이 없습니다' }),
                ...posts.map((c) => h('option', { value: `-100${c.id}`, selected: `-100${c.id}` === copyState.dst, text: label(c) })));
            const known = chs.some((c) => `-100${c.id}` === copyState.srcSel);
            if (copyState.srcSel !== MANUAL && !known) copyState.srcSel = '';
            clear(srcSel).append(h('option', { value: '', text: chs.length ? `가입한 채널에서 고르세요 (${chs.length}개)` : '가입한 채널이 없습니다' }),
                ...chs.map((c) => h('option', { value: `-100${c.id}`, selected: `-100${c.id}` === copyState.srcSel, text: label(c) })),
                h('option', { value: MANUAL, selected: copyState.srcSel === MANUAL, text: '직접 넣기 (가입하지 않은 공개 채널 @이름·링크)' }));
            manualBox.style.display = srcSel.value === MANUAL ? '' : 'none';
        }
        const showSource = () => {
            const s = copyState.source;
            clear(srcInfo);
            if (!s) return;
            const n = (v) => (v === null || v === undefined ? '?' : v.toLocaleString());
            srcInfo.append(h('strong', { text: s.title }), s.username ? ` (@${s.username})` : '',
                ` · 메시지 ${n(s.messages)}개 · 동영상 ${n(s.videos)}개 · 파일 ${n(s.files)}개`);
            if (s.protected) srcInfo.append(h('div', { class: 'error', text: '이 채널은 저장·전달 제한(보호된 콘텐츠)이 켜져 있어 복사할 수 없습니다.' }));
        };
        async function checkSource() {
            const src = srcValue();
            copyState.source = null; copyState.files = []; copyState.next = 0; copyState.picked.clear(); showSource();
            if (!src) { if (rangeSel.value === 'pick') drawFiles(); return; }
            checkBtn.disabled = true;
            try { copyState.source = (await post('api/tgup/copy', { action: 'preview', account: accSel.value, src })).source; showSource(); } catch (e) { toast(e.message, 'error', 6000); } finally { checkBtn.disabled = false; }
            if (rangeSel.value === 'pick') loadFiles(false);
        }
        srcSel.addEventListener('change', () => {
            copyState.srcSel = srcSel.value;
            manualBox.style.display = srcSel.value === MANUAL ? '' : 'none';
            if (srcSel.value === MANUAL) { copyState.source = null; showSource(); srcIn.focus(); return; }
            checkSource();
        });
        checkBtn.addEventListener('click', () => { copyState.src = srcIn.value.trim(); checkSource(); });
        srcIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') { copyState.src = srcIn.value.trim(); checkSource(); } });
        accSel.addEventListener('change', () => { copyState.account = accSel.value; copyState.source = null; showSource(); loadChannels(); });
        dstSel.addEventListener('change', () => { copyState.dst = dstSel.value; });
        startBtn.addEventListener('click', async () => {
            const src = srcValue();
            if (!src) { toast('원본 채널을 골라 주세요.', 'error'); return; }
            if (!dstSel.value) { toast('올릴 채널을 골라 주세요.', 'error'); return; }
            if (dstSel.value === src) { toast('원본과 올릴 채널이 같습니다.', 'error'); return; }
            if (copyState.source && copyState.source.protected) { toast('원본 채널이 저장·전달을 막아 두어 복사할 수 없습니다.', 'error'); return; }
            const ids = [...copyState.picked.keys()].sort((x, y) => x - y);
            if (rangeSel.value === 'pick' && !ids.length) { toast('옮길 파일을 골라 주세요.', 'error'); return; }
            startBtn.disabled = true;
            try {
                const s = copyState.source || {};
                const srcTitle = s.title || (srcSel.value !== MANUAL && srcSel.selectedOptions[0] ? srcSel.selectedOptions[0].textContent : src);
                await post('api/tgup/copy', { action: 'start', account: accSel.value, src, src_id: s.id || 0, src_title: srcTitle,
                    dst: dstSel.value, dst_title: dstSel.selectedOptions[0] ? dstSel.selectedOptions[0].textContent : '', kind: kindSel.value, range: rangeSel.value,
                    limit: limitIn.value, ids, first_name: ids.length ? copyState.picked.get(ids[0]) : '', last_name: ids.length ? copyState.picked.get(ids[ids.length - 1]) : '',
                    drop_author: dropAuthor.checked, drop_captions: dropCap.checked });
                toast('복사를 시작합니다.', 'success');
                copyState.picked.clear();
                renderCopy(pane);
            } catch (e) { toast(e.message, 'error', 6000); startBtn.disabled = false; }
        });

        manualBox.style.display = copyState.srcSel === MANUAL ? '' : 'none';
        pane.append(h('div', { class: 'mirror-rule' },
            field('계정 (원본 채널을 볼 수 있고, 올릴 채널에 글을 쓸 수 있는 계정)', accSel),
            field('원본 채널 (이 계정이 가입한 채널)', h('div', {}, srcSel, manualBox)),
            srcInfo,
            field('올릴 채널 (내가 글을 쓸 수 있는 채널)', dstSel),
            field('옮길 것', kindSel),
            field('범위', h('div', {}, rangeSel, rangeBox), '시작할 때 원본의 마지막 글까지로 정합니다 - 복사하는 동안 새로 올라온 글은 옮기지 않습니다. 파일 골라서는 새 것부터 보이고, 옮길 때는 오래된 것부터 옮깁니다.'),
            h('div', { class: 'toolbar' },
                h('label', { class: 'check', title: '"Forwarded from …" 표시 없이 내 채널에 올린 글처럼' }, dropAuthor, ' 출처(전달 표시) 숨기기'),
                h('label', { class: 'check' }, dropCap, ' 캡션 빼기'), startBtn),
            h('p', { class: 'field-hint', text: '텔레그램 안에서 전달하므로 받았다가 다시 올리지 않습니다 (크기와 상관없이 빠르고 인코딩·나누기 없음). '
                + '원본이 저장·전달 제한을 켜 둔 채널은 복사할 수 없습니다. 많이 옮기면 텔레그램이 잠깐 기다리라고 하는데(FLOOD_WAIT) 그 시간만큼 쉬고 이어서 합니다. '
                + '권리가 있는 콘텐츠만 옮겨 주세요.' })));
        showSource();
        syncRange();
        loadChannels();

        pane.append(h('h3', { text: '복사 작업' }));
        renderCopyList(pane, jobs.jobs || [], pane);
    }
    function renderCopyList(box, list, pane) {
        clearTimeout(copyTimer);
        const act = (j, action, label, ic) => h('button', { class: 'btn btn-sm', on: { click: async () => {
            try { await post('api/tgup/copy', { action, id: j.id }); refreshCopyJobs(pane); } catch (e) { toast(e.message, 'error'); }
        } } }, icon(ic), ` ${label}`);
        const fmtTime = (t) => (t ? new Date(t * 1000).toLocaleString() : '');
        box.append(list.length ? h('div', { class: 'mirror-table', role: 'table' }, list.map((j) => {
            let st = COPY_STATUS[j.status] || j.status;
            if (j.status === 'flood' && j.flood_until) st += ` (${Math.max(0, Math.ceil((j.flood_until - Date.now() / 1000) / 60))}분 남음)`;
            return h('div', { class: 'mirror-row copy-row', role: 'row' },
                h('div', { class: 'mirror-cell grow' },
                    h('strong', { text: `${j.src_title} → ${j.dst_title}` }),
                    h('div', { class: 'muted', text: `${j.kind_label} · ${j.range === 'recent' ? `최근 ${j.limit}개` : j.range === 'pick' ? `파일 ${(j.count || 0).toLocaleString()}개 (${j.first_name}${j.count > 1 ? ` ~ ${j.last_name}` : ''})` : j.range === 'ids' ? `#${j.from_id || 1}~${j.to_id || '끝'}` : '전부'}`
                        + `${j.drop_author ? ' · 출처 숨김' : ''}${j.drop_captions ? ' · 캡션 뺌' : ''} · ${fmtTime(j.created)}` }),
                    j.error ? h('div', { class: 'error', text: j.error }) : null),
                h('div', { class: 'mirror-cell' }, h('div', { text: st }),
                    h('div', { class: 'muted', text: `${(j.copied || 0).toLocaleString()}개 옮김${j.status === 'done' ? '' : ` · ${j.percent}%`}` })),
                h('div', { class: 'mirror-cell copy-acts' },
                    ['waiting', 'running', 'flood'].includes(j.status) ? act(j, 'cancel', '멈추기', 'stop') : null,
                    ['error', 'cancelled'].includes(j.status) ? act(j, 'retry', '이어서 하기', 'rotate-right') : null,
                    !['waiting', 'running', 'flood'].includes(j.status) ? act(j, 'remove', '목록에서 빼기', 'trash') : null));
        })) : h('p', { class: 'muted', text: '아직 복사한 것이 없습니다.' }));
        if (list.some((j) => ['waiting', 'running', 'flood'].includes(j.status))) {
            const tick = () => { if (pane.hidden) return; if (document.hidden) { copyTimer = setTimeout(tick, 5000); return; } refreshCopyJobs(pane); };
            copyTimer = setTimeout(tick, 3000);
        }
    }
    // 진행 중에는 목록만 다시 (입력 중인 양식은 그대로)
    async function refreshCopyJobs(pane) {
        const h3 = [...pane.querySelectorAll('h3')].find((x) => x.textContent === '복사 작업');
        if (!h3) return;
        let jobs;
        try { jobs = await api('api/tgup/copy'); } catch (e) { copyTimer = setTimeout(() => refreshCopyJobs(pane), 5000); return; }
        const tmp = h('div');
        renderCopyList(tmp, jobs.jobs || [], pane);
        while (h3.nextSibling) h3.nextSibling.remove();
        h3.after(...tmp.childNodes);
    }

    // ── 파일 골라 보내기 ──
    // 폴더(rclone 드라이브) 규칙을 고르고 그 폴더 안을 돌아다니며 파일을 골라 진행 목록에 넣는다.
    // 고른 파일은 제외 정규식·자막 기다리기를 건너뛴다. 이미 올린 파일은 [다시 올리기]를 켜야 다시 올린다
    const fmtBytes = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(2)}GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}MB` : `${Math.max(1, Math.round(n / 1e3))}KB`);
    const sendState = { rule: '', sub: '' };
    async function renderSend(pane) {
        clear(pane).appendChild(loading());
        let st;
        try { st = await api('api/tgup'); } catch (e) { clear(pane).append(h('p', { class: 'muted error', text: e.message })); return; }
        const rules = (st.settings.rules || []).filter((r) => r.kind === 'folder' && !r.shyni && r.media !== 'youtube' && r.media !== 'tv');
        clear(pane);
        if (!rules.length) {
            pane.append(h('p', { class: 'muted', text: '폴더(rclone 드라이브) 규칙이 없습니다. [규칙] 탭에서 rclone 드라이브 · 폴더(또는 음악) 규칙을 먼저 만들어 주세요.' }));
            return;
        }
        if (!rules.some((r) => r.id === sendState.rule)) { sendState.rule = rules[0].id; sendState.sub = ''; }
        const ruleSel = h('select', { class: 'select' }, rules.map((r) => h('option', {
            value: r.id, selected: r.id === sendState.rule,
            text: `${r.media === 'music' ? '🎵 ' : ''}${r.section_title || r.folder} → ${r.channel_title || r.channel}${r.enabled ? '' : ' (꺼짐)'}`,
        })));
        const againIn = h('input', { type: 'checkbox' });
        const sendBtn = h('button', { class: 'btn btn-accent', disabled: true }, icon('paper-plane'), ' 보내기');
        const allIn = h('input', { type: 'checkbox', title: '이 폴더의 파일 모두' });
        const listBox = h('div', { class: 'send-list' });
        const crumb = h('div', { class: 'toolbar send-crumb' });
        const picked = new Map();   // key -> 파일 이름 (폴더를 옮겨 다녀도 고른 것은 남는다)
        const pickedDirs = new Map();   // 폴더 경로 -> 이름 (그 안의 파일 모두 - 하위 폴더까지, 보낼 때 서버가 펼친다)
        const syncBtn = () => {
            sendBtn.disabled = !picked.size && !pickedDirs.size;
            const parts = [picked.size ? `파일 ${picked.size}개` : '', pickedDirs.size ? `폴더 ${pickedDirs.size}개` : ''].filter(Boolean);
            sendBtn.lastChild.textContent = parts.length ? ` 보내기 (${parts.join(' · ')})` : ' 보내기';
        };
        async function show(sub) {
            sendState.sub = sub;
            clear(listBox).appendChild(loading());
            let d;
            try { d = await api(`api/tgup/files?${new URLSearchParams({ rule: sendState.rule, sub })}`); } catch (e) {
                clear(listBox).append(h('p', { class: 'muted error', text: e.message }));
                if (sub) listBox.append(h('button', { class: 'btn btn-sm', on: { click: () => show('') } }, icon('arrow-up'), ' 규칙 폴더로'));
                return;
            }
            // 위치: 규칙 폴더 / 하위 / 폴더
            const parts = sub ? sub.split('/') : [];
            clear(crumb).append(h('button', { class: 'btn btn-sm', on: { click: () => show('') } }, icon('folder'), ` ${d.folder}`),
                ...parts.map((p, i) => [h('span', { class: 'muted', text: '/' }),
                    h('button', { class: 'btn btn-sm', on: { click: () => show(parts.slice(0, i + 1).join('/')) } }, p)]).flat());
            clear(listBox);
            if (sub) listBox.append(h('button', { class: 'send-row send-dir', type: 'button', on: { click: () => show(parts.slice(0, -1).join('/')) } },
                icon('arrow-up'), h('span', { text: '위로' })));
            d.dirs.forEach((n) => {
                const path = sub ? `${sub}/${n}` : n;
                const c = h('input', { type: 'checkbox', checked: pickedDirs.has(path), title: '이 폴더의 파일 모두 (하위 폴더까지)' });
                c.addEventListener('change', () => { if (c.checked) pickedDirs.set(path, n); else pickedDirs.delete(path); syncBtn(); });
                listBox.append(h('div', { class: 'send-row send-dir send-dir-pick' }, c,
                    h('button', { class: 'send-dir-open', type: 'button', title: '폴더 열기', on: { click: () => show(path) } },
                        icon('folder'), h('span', { text: n }))));
            });
            const boxes = [];
            d.files.forEach((f) => {
                const c = h('input', { type: 'checkbox', checked: picked.has(f.key) });
                c.addEventListener('change', () => { if (c.checked) picked.set(f.key, f.name); else picked.delete(f.key); syncBtn(); });
                boxes.push([c, f]);
                listBox.append(h('label', { class: 'send-row send-file' }, c, icon(d.music ? 'music' : 'film'), h('span', { class: 'send-name', text: f.name }),
                    f.queued ? h('span', { class: 'chip', text: '진행 목록에 있음' }) : f.sent ? h('span', { class: 'chip chip-ok', text: '올림' }) : null,
                    h('span', { class: 'muted', text: fmtBytes(f.size) })));
            });
            allIn.checked = !!boxes.length && boxes.every(([c]) => c.checked);
            allIn.disabled = !boxes.length;
            allIn.onchange = () => {
                boxes.forEach(([c, f]) => { c.checked = allIn.checked; if (allIn.checked) picked.set(f.key, f.name); else picked.delete(f.key); });
                syncBtn();
            };
            if (!d.dirs.length && !d.files.length) listBox.append(h('p', { class: 'muted', text: d.music ? '음악 파일이 없습니다.' : '동영상 파일이 없습니다.' }));
        }
        ruleSel.addEventListener('change', () => { sendState.rule = ruleSel.value; picked.clear(); pickedDirs.clear(); syncBtn(); show(''); });
        sendBtn.addEventListener('click', async () => {
            sendBtn.disabled = true;
            try {
                if (pickedDirs.size) toast('고른 폴더의 파일을 찾는 중... (드라이브에 따라 시간이 걸릴 수 있습니다)');
                const r = await post('api/tgup/send', { rule: sendState.rule, keys: [...picked.keys()], dirs: [...pickedDirs.keys()], again: againIn.checked });
                toast(r.count ? `${r.count}개를 진행 목록에 넣었습니다.` : '이미 진행 목록에 있습니다.', 'success');
                picked.clear();
                pickedDirs.clear();
                showTab('status');
            } catch (e) { toast(e.message, 'error', 6000); syncBtn(); }
        });
        pane.append(h('div', { class: 'mirror-rule' },
            field('규칙 (올릴 폴더 → 텔레그램 채널)', ruleSel),
            crumb,
            h('div', { class: 'toolbar' }, h('label', { class: 'check' }, allIn, ' 이 폴더의 파일 모두'),
                h('label', { class: 'check', title: '같은 파일·파일 이름·회차를 이미 올렸어도 다시 올립니다' }, againIn, ' 이미 올린 파일도 다시 올리기'),
                sendBtn),
            listBox,
            h('p', { class: 'field-hint', text: '폴더를 옮겨 다니며 여러 폴더의 파일을 함께 고를 수 있습니다. 폴더 앞을 체크하면 그 폴더의 파일 모두(하위 폴더까지, 이미 올린 파일은 빼고)를 보냅니다. 고른 파일은 진행 목록 끝에 들어가고, 제외 정규식·자막 기다리기는 건너뜁니다 (나머지 처리 - 인코딩·자막 입히기·나누기, 음악은 태그 캡션 - 는 규칙대로).' })));
        show(sendState.rule === ruleSel.value ? sendState.sub : '');
    }

    // ── 폴더 고르기 ──
    function pickFolder(input) {
        const body = h('div', { class: 'folder-pick' });
        const useBtn = h('button', { class: 'btn btn-accent' }, icon('check'), ' 이 폴더로');
        const m = modal('폴더 고르기', body, [useBtn]);
        let current = '';
        useBtn.addEventListener('click', () => { if (current) { input.value = current; m.close(); } });
        const entry = (ic, text, sub, go) => h('button', { class: 'folder-pick-item', type: 'button', on: { click: go } },
            icon(ic), h('span', { text }), sub ? h('span', { class: 'muted', text: ` ${sub}` }) : null);
        async function show(path) {
            current = path;
            useBtn.disabled = !path;
            clear(body).appendChild(loading());
            let d;
            try { d = await api(`api/tgup/folders?path=${encodeURIComponent(path)}`); } catch (e) {
                clear(body).append(h('p', { class: 'muted error', text: e.message }), entry('arrow-up', '위로', '', () => show(folderParent(path))));
                return;
            }
            clear(body);
            if (!path) {
                body.append(h('p', { class: 'field-hint', text: d.mounts.length || d.remotes.length
                    ? 'rclone 드라이브를 고른 뒤 올릴 하위 폴더로 들어가 [이 폴더로]를 누르세요.' : (d.note || 'rclone 드라이브를 찾지 못했습니다.') }),
                ...d.mounts.map((x) => entry('hard-drive', x.path, `rclone ${x.remote}`, () => show(x.path))),
                ...d.remotes.map((x) => entry('cloud', x, 'rclone 원격', () => show(x))),
                entry('folder', '/mnt', '이 컴퓨터', () => show('/mnt')), entry('folder', '/', '이 컴퓨터', () => show('/')));
                return;
            }
            body.append(h('p', { class: 'folder-pick-path', text: path }), entry('arrow-up', '위로', '', () => show(folderParent(path))),
                ...d.dirs.map((n) => entry('folder', n, '', () => show(folderJoin(path, n)))));
            if (!d.dirs.length) body.append(h('p', { class: 'muted', text: '하위 폴더가 없습니다.' }));
        }
        show(input.value.trim());
    }

    // ── 규칙 ──
    let rulesTabSel = 'common';   // 규칙 탭: 마지막으로 본 탭 ('common' 또는 규칙 id)
    async function renderRules(pane) {
        clear(pane).appendChild(loading());
        let data, opts;
        try { [data, opts] = await Promise.all([api('api/tgup'), api('api/tgup/options')]); }
        catch (e) { clear(pane).appendChild(h('p', { class: 'muted error', text: e.message })); return; }
        const st = data.settings;
        const channelsP = {};   // 계정 id -> 채널 목록 (한 번 받은 것은 기억)
        const loadChannels = (acc) => (channelsP[acc] = channelsP[acc]
            || api(`api/tgup/channels?account=${encodeURIComponent(acc)}`).then((r) => r.channels).catch((e) => { delete channelsP[acc]; throw e; }));
        const intervalIn = h('input', { class: 'input', type: 'number', min: '2', max: '1440', value: String(st.interval) });
        const hw = opts.encoders || {};
        const encSel = h('select', { class: 'select' }, [['auto', `자동 (${['nvenc', 'qsv', 'vaapi'].filter((n) => hw[n]).map((n) => ({ nvenc: 'NVIDIA', qsv: 'Intel Quick Sync', vaapi: 'VAAPI' })[n])[0] || '그래픽 인코더 없음 - CPU'})`],
            ['cpu', 'CPU (libx264)'], ['nvenc', `NVIDIA NVENC${hw.nvenc ? '' : ' (안 됨)'}`], ['qsv', `Intel Quick Sync${hw.qsv ? '' : ' (안 됨)'}`],
            ['vaapi', `VAAPI (Intel·AMD)${hw.vaapi ? '' : ' (안 됨)'}`]].map(([v, t]) => h('option', { value: v, text: t, selected: (st.encoder || 'auto') === v })));
        const hoursSel = h('select', { class: 'select' }, [['', '언제나'], ['1-7', '새벽 1시~7시'], ['0-8', '밤 12시~아침 8시'], ['22-7', '밤 10시~아침 7시'], ['9-18', '낮 9시~6시']].map(([v, t]) =>
            h('option', { value: v, text: t, selected: (st.hours || '') === v })));
        const presetSel = h('select', { class: 'select' }, [['veryfast', '보통 (veryfast)'], ['superfast', '빠르게 (superfast)'], ['ultrafast', '가장 빠르게 (ultrafast, 파일이 큼)']].map(([v, t]) =>
            h('option', { value: v, text: t, selected: (st.cpu_preset || 'superfast') === v })));
        // 하드섭 자동 판단 (선택): 자막 기다리는 항목의 5분 간격 장면을 LLM(이미지를 보는 모델 - Gemini 등)에게 보여 판단
        const llm = st.hardsub_llm || {};
        const llmOn = h('input', { type: 'checkbox', checked: !!llm.enabled });
        const llmAuto = h('input', { type: 'checkbox', checked: llm.auto !== false });
        const llmUrl = h('input', { class: 'input', placeholder: 'http://127.0.0.1:4000 (LiteLLM 주소)', value: llm.url || '' });
        const llmModel = h('input', { class: 'input', placeholder: 'LiteLLM의 model_name (예: gemini-flash)', value: llm.model || '' });
        const llmKey = h('input', { class: 'input', type: 'password', autocomplete: 'off',
            placeholder: data.llm_key_env ? '.env의 키를 씀' : data.llm_key ? '저장됨 (바꾸려면 새로 넣기, 지우려면 -)' : 'LiteLLM 키 (없으면 비움)', disabled: !!data.llm_key_env });
        const llmTestOut = h('span', { class: 'muted' });
        const llmTestBtn = h('button', { class: 'btn btn-sm', type: 'button', on: { click: async () => {
            llmTestBtn.disabled = true;
            llmTestOut.className = 'muted';
            llmTestOut.textContent = '확인 중... (작은 그림을 한 번 보내 봅니다)';
            try {
                const r = await post('api/tgup/llm_test', { url: llmUrl.value.trim(), model: llmModel.value.trim(), key: llmKey.value.trim() });
                llmTestOut.className = r.ok ? 'ok' : 'muted error';
                llmTestOut.textContent = r.ok ? `✓ 정상 - ${r.verdict} · ${(r.ms / 1000).toFixed(1)}초 (${r.endpoint})`
                    : `✗ ${r.error}${r.hint ? ` → ${r.hint}` : ''}`;
            } catch (e) { llmTestOut.className = 'muted error'; llmTestOut.textContent = `✗ ${e.message}`; }
            finally { llmTestBtn.disabled = false; }
        } } }, icon('plug-circle-check'), ' 설정 확인');
        const llmBox = h('div', { class: 'mirror-rule' },
            h('h3', { class: 'pane-title' }, icon('wand-magic-sparkles'), ' 하드섭 자동 판단 (LLM, 선택)'),
            h('p', { class: 'field-hint', text: '자막을 기다리는 영상의 5분 간격 장면을 이미지를 볼 수 있는 모델(Gemini 등)에게 보여 화면에 한국어 자막이 박혀 있는지(하드섭) 판단합니다. '
                + '한 항목에 한 번만 묻고, 판단은 진행 상태의 자막 기다림 줄에 나옵니다. 끄면 지금처럼 사람이 장면을 보고 [지금 올리기].' }),
            h('label', { class: 'check' }, llmOn, ' 켜기'),
            h('div', { class: 'row-2' }, field('LiteLLM 주소', llmUrl), field('모델', llmModel, '이미지를 받는 모델이어야 합니다 (글자 전용 모델은 안 됨).')),
            field('키', llmKey, '.env의 HARDSUB_LLM_API_KEY(또는 LITELLM_API_KEY)가 있으면 그것을 씁니다.'),
            h('label', { class: 'check' }, llmAuto, ' "한국어 하드섭"(확신 70% 이상)으로 판단하면 기다리지 않고 바로 올리기 (끄면 판단만 표시)'),
            h('div', { class: 'toolbar' }, llmTestBtn, llmTestOut));
        const prioSel = h('select', { class: 'select' }, [['low', '낮게 (Plex 재생 등이 먼저 - 바쁘면 느림)'], ['normal', '조금 낮게 (바쁜 서버에서도 꾸준히)'], ['high', '보통 (다른 프로그램과 같게 - 가장 빠름, 그동안 서버가 느려질 수 있음)']].map(([v, t]) =>
            h('option', { value: v, text: t, selected: (st.encode_priority || 'low') === v })));
        const hwDecIn = h('input', { type: 'checkbox', checked: st.hw_decode !== false });
        const mountIn = h('input', { type: 'checkbox', checked: st.mount_direct !== false });
        const parSel = h('select', { class: 'select' }, [[0, '자동 (프리미엄 4 · 일반 2)'], [1, '1 (예전처럼 하나씩)'], [2, '2'], [4, '4'], [8, '8']].map(([v, t]) =>
            h('option', { value: String(v), text: t, selected: (st.upload_parallel || 0) === v })));
        const slotsSel = h('select', { class: 'select' }, [1, 2, 3, 4].map((v) => h('option', { value: String(v), text: `${v}개${v === 1 ? ' (기본)' : ''}`, selected: (st.encode_slots || 1) === v })));
        const excludeIn = h('textarea', { class: 'input', rows: '3', placeholder: 'S101\nS201', spellcheck: false });
        excludeIn.value = (st.exclude || []).join('\n');
        const maxSel = h('select', { class: 'select' }, [[0, '자동 (프리미엄 계정이면 4GB, 아니면 2GB)'], [2, '2GB로 고정 (일반 계정)'], [4, '4GB로 고정 (텔레그램 프리미엄)']].map(([v, t]) =>
            h('option', { value: String(v), text: t, selected: st.max_gb === v })));
        const rulesBox = h('div', { class: 'mirror-rules' });
        const rows = [];
        // [공통] [규칙1] [규칙2] … 탭 - 규칙이 많아도 한 번에 하나만 보이게 (고른 탭은 다시 그려도 기억: rulesTabSel)
        const ruleTabs = h('div', { class: 'tgup-subtabs rule-tabs', role: 'tablist' });
        const KIND_NAME = { plex: 'Plex', shyni: '샤이니', folder: '폴더', music: '음악', youtube: '유튜브·X', ytlist: '유튜브 재생목록', tv: 'TV 녹화' };
        let commonBox = null;
        let cur = 'common';   // 'common' 또는 규칙 row
        const selectTab = (t) => {
            cur = t === 'common' || rows.includes(t) ? t : 'common';
            rulesTabSel = cur === 'common' ? 'common' : (cur.id || rows.indexOf(cur));
            if (commonBox) commonBox.forEach((el) => el.classList.toggle('hidden', cur !== 'common'));
            rows.forEach((x) => x.card.classList.toggle('hidden', x !== cur));
            drawTabs();
        };
        const drawTabs = () => {
            const btn = (t, label, title, off) => h('button', { type: 'button', role: 'tab', class: `${cur === t ? 'is-on' : ''}${off ? ' rule-tab-off' : ''}`,
                'aria-selected': String(cur === t), title, on: { click: () => selectTab(t) } }, label);
            clear(ruleTabs).append(btn('common', h('span', {}, icon('gear'), ' 공통'), '확인 간격·인코더·제외 파일·하드섭 판단·디스코드 알림'),
                ...rows.map((x, i) => { const l = x.label(); return btn(x, `${i + 1}. ${l.text}`, `${l.title}${l.off ? ' (꺼짐)' : ''}`, l.off); }),
                h('button', { type: 'button', class: 'rule-tab-add', title: '규칙 추가', on: { click: () => { addRule(); selectTab(rows[rows.length - 1]); } } }, icon('plus')));
        };
        const opt = (v, t, sel, name) => h('option', { value: v, text: t, selected: sel, dataset: { name: name || t } });

        const addRule = (r = {}) => {
            const enabledIn = h('input', { type: 'checkbox', checked: r.enabled !== false });
            const isMusic = r.media === 'music';
            const isYt = r.media === 'youtube' && !r.playlist;
            const isYtList = r.media === 'youtube' && !!r.playlist;
            const isTv = r.media === 'tv';
            const isShy = !!r.shyni;
            const shyni = opts.shyni || { on: false, sections: [] };
            const kindSel = h('select', { class: 'select' }, opt('plex', 'Plex 라이브러리', r.kind !== 'folder' && !!opts.plex.length),
                opt('shyni', '샤이니 라이브러리', isShy),
                opt('folder', 'rclone 드라이브 · 폴더', (r.kind === 'folder' && !isShy && !isMusic && !isYt && !isYtList && !isTv) || (!opts.plex.length && !isShy && !isMusic && !isYt && !isYtList && !isTv && r.kind !== 'folder')),
                opt('music', '음악 (rclone 드라이브 · 폴더)', isMusic),
                opt('youtube', '유튜브·X 링크', isYt),
                opt('ytlist', '유튜브 재생목록 (저장하면 자동 올리기)', isYtList),
                opt('tv', 'TV 녹화 (녹화한 것 올리기)', isTv));
            // 음악 규칙: 처음 켤 때 폴더에 이미 있는 곡도 올릴지
            const existIn = h('input', { type: 'checkbox', checked: !!r.upload_existing });
            const playlistExistIn = h('input', { type: 'checkbox', checked: !!r.upload_existing });
            const playlistIn = h('input', { class: 'input', type: 'url', placeholder: 'https://www.youtube.com/playlist?list=...',
                value: r.playlist ? `https://www.youtube.com/playlist?list=${r.playlist}` : '' });
            const playlistField = field('유튜브 재생목록 주소', playlistIn);
            const playlistNote = h('p', { class: 'field-hint', text: '유튜브에서 이 재생목록에 영상을 저장하면 확인 간격마다 새 영상을 찾아 이 채널에 올립니다. 재생목록은 "일부 공개"나 "공개"여야 합니다 (비공개·나중에 볼 동영상은 [유튜브·X 보내기] 탭에 쿠키를 넣어야 읽을 수 있음). 재생목록에서 빼도 이미 올린 것은 지우지 않습니다.' + (data.ytdlp ? '' : ' ⚠ 서버에 yt-dlp가 없습니다 - 설치 폴더에서 venv/bin/pip install yt-dlp') });
            const playlistExistRow = h('label', { class: 'check' }, playlistExistIn, ' 처음 켤 때 이미 들어 있는 영상도 올리기');
            const folderIn = h('input', { class: 'input', placeholder: '/mnt/gdrive/영화 또는 gdrive:영화', value: r.shyni ? '' : r.folder || '' });
            const pickBtn = h('button', { class: 'btn', type: 'button', on: { click: () => pickFolder(folderIn) } }, icon('folder-open'), ' 고르기');
            const heightSel = h('select', { class: 'select' }, [[720, '720p'], [480, '480p'], [1080, '1080p'], [0, '원본 그대로']].map(([v, t]) =>
                h('option', { value: String(v), text: t, selected: (r.height ?? 720) === v })));
            const plexSel = h('select', { class: 'select' }, opt('', 'Plex 라이브러리 고르기', !r.section),
                ...opts.plex.flatMap((p) => p.sections.map((sec) => opt(`${p.id}|${sec.key}`, `${sec.title} (${sec.type === 'show' ? 'TV' : '영화'})`,
                    r.plex === p.id && r.section === sec.key, sec.title))));
            const shySel = h('select', { class: 'select' }, opt('', '샤이니 라이브러리 고르기', !r.shyni),
                ...shyni.sections.map((sec) => opt(sec.key, `${sec.title} (${sec.type === 'show' ? 'TV' : '영화'})`, r.shyni === sec.key, sec.title)),
                ...(r.shyni && !shyni.sections.some((s) => s.key === r.shyni) ? [opt(r.shyni, r.section_title || r.shyni, true, r.section_title)] : []));
            const chSel = h('select', { class: 'select' }, r.channel ? opt(r.channel, r.channel_title || r.channel, true) : opt('', '채널 고르기', true));
            // 올릴 텔레그램 계정 (로그인한 계정들 - 규칙의 계정이 지금 로그인 안 돼 있어도 그대로 보여 준다)
            const accIds = opts.telegram.map((t) => t.id);
            const accSel = h('select', { class: 'select' }, opt('auto', '텔레그램 (자동 - 놀고 있는 계정)', !!r.tg_auto),
                ...opts.telegram.map((t) => opt(t.id, t.name, !r.tg_auto && (r.tg || 'tg') === t.id)),
                ...(r.tg && !accIds.includes(r.tg) ? [opt(r.tg, `${r.tg} (로그인 안 됨)`, true)] : []));
            const burnIn = h('input', { type: 'checkbox', checked: r.burn_subs !== false });
            // 구글 드라이브에서 바로 재생되는 영상(MP4·H.264)은 올리지 않기 - 그 밖의 영상만 인코딩해 올림 (YMPlayer 드라이브에서 바로 재생)
            const cloudIn = h('input', { type: 'checkbox', checked: !!r.skip_cloud });
            const cloudRow = h('label', { class: 'check', title: 'MP4(H.264 8비트, 소리 AAC·MP3)는 YMPlayer의 [드라이브에서 바로 재생]으로 보면 되니 인코딩·업로드를 건너뜁니다. 파일 골라 보내기는 이 설정과 상관없이 올립니다.' },
                cloudIn, ' 드라이브에서 바로 재생되는 영상(MP4·H.264)은 올리지 않음 - 그 밖의 영상만 인코딩해 올림');
            // 원본 삭제: 다 올린 뒤 원본 파일을 지운다 (기본은 지우지 않음, Plex·폴더·음악 규칙만)
            const delSrcIn = h('input', { type: 'checkbox', checked: !!r.delete_src });
            const delSrcRow = h('label', { class: 'check', title: '텔레그램에 다 올린 뒤에만 지웁니다 (건너뜀·실패·[가장 최근 것 하나 올려 보기]는 지우지 않음). rclone 원격은 rclone deletefile로, Plex는 이 서버에서 보이는 파일 경로로 지웁니다. 되돌릴 수 없습니다.' },
                delSrcIn, ' 원본 삭제 - 다 올리면 원본 파일을 지움 (되돌릴 수 없음)');
            delSrcIn.addEventListener('change', () => {
                if (delSrcIn.checked && !confirm('다 올린 원본 파일을 지웁니다 (휴지통 없이, 되돌릴 수 없음). 켤까요? (저장해야 반영됩니다)')) delSrcIn.checked = false;
            });
            const minIn = h('input', { class: 'input mirror-days', type: 'number', min: '0', max: '525600', step: '10',
                value: String(r.wait_min ?? (r.wait_hours !== undefined ? r.wait_hours * 60 : 720)) });
            // 같이 올릴 다른 계정 (놀고 있는 계정이 가져가고, 한 계정에 문제가 생기면 다른 계정이 이어 올림)
            const altBox = h('div', { class: 'toolbar mirror-alt' });
            const altField = field('같이 올릴 다른 계정', altBox, '고른 계정도 이 채널에 글을 쓸 수 있어야 합니다. 놀고 있는 계정이 보낼 차례에 가져가고, '
                + '한 계정에 문제(로그아웃·세션 만료·채널 권한·요청 제한·연결 끊김)가 생기면 다른 계정이 이어 올립니다. (계정을 "자동"으로 고르면 모든 계정)');
            const altChecks = {};
            const baseAcc = () => (accSel.value === 'auto' ? ((opts.telegram.find((t) => t.id === r.tg) || opts.telegram[0] || {}).id || 'tg') : accSel.value || r.tg || 'tg');
            const fillAlt = () => {
                altField.classList.toggle('hidden', accSel.value === 'auto');   // 자동이면 모든 계정이라 따로 고를 것 없음
                const main = baseAcc();
                const keep = new Set(Object.entries(altChecks).filter(([, c]) => c.checked).map(([k]) => k));
                if (!Object.keys(altChecks).length) (r.tg_alt || []).forEach((a) => keep.add(a));
                clear(altBox);
                Object.keys(altChecks).forEach((k) => delete altChecks[k]);
                const ids = [...new Set([...opts.telegram.map((t) => t.id), ...(r.tg_alt || [])])].filter((id) => id !== main);
                if (!ids.length) { altBox.append(h('span', { class: 'muted', text: '다른 텔레그램 계정이 없습니다 (텔레그램 계정 탭에서 더할 수 있음).' })); return; }
                for (const id of ids) {
                    const t = opts.telegram.find((x) => x.id === id);
                    const c = h('input', { type: 'checkbox', checked: keep.has(id) });
                    altChecks[id] = c;
                    altBox.append(h('label', { class: 'check' }, c, ` ${t ? t.name : `${id} (로그인 안 됨)`}`));
                }
            };
            // 임시 채널: 다른 계정이 이 채널로 올리는 동안 놀고 있는 계정은 임시 채널로 올린 뒤 이 채널로 옮김 (전달, 출처 숨김)
            // 임시 채널 (여러 개): 다른 계정이 이 채널로 올리는 동안 놀고 있는 계정은 비어 있는 임시 채널로 올린 뒤 이 채널로 옮김 (전달, 출처 숨김)
            const relayBox = h('div', { class: 'toolbar mirror-alt' });
            const relayChecks = {};   // 채널 id -> {c: 체크박스, title}
            const relayInit = (r.relay_channels && r.relay_channels.length ? r.relay_channels : (r.relay_channel ? [r.relay_channel] : [])).map(String);
            const relayTitles = { ...(r.relay_titles || {}), ...(r.relay_channel && r.relay_title ? { [r.relay_channel]: r.relay_title } : {}) };
            const drawRelay = (list) => {
                const keep = Object.keys(relayChecks).length
                    ? Object.entries(relayChecks).filter(([, x]) => x.c.checked).map(([k]) => k) : relayInit;
                clear(relayBox);
                Object.keys(relayChecks).forEach((k) => delete relayChecks[k]);
                const known = new Map(list.map((c) => [String(c.id), c.title]));
                keep.forEach((k) => { if (!known.has(k)) known.set(k, relayTitles[k] || k); });   // (목록에 없는 채널도 고른 것은 보이게)
                const ids = [...known.keys()].filter((id) => id !== chSel.value);
                if (!ids.length) { relayBox.append(h('span', { class: 'muted', text: '고를 채널이 없습니다.' })); return; }
                for (const id of ids) {
                    const c = h('input', { type: 'checkbox', checked: keep.includes(id) });
                    relayChecks[id] = { c, title: known.get(id) };
                    relayBox.append(h('label', { class: 'check' }, c, ` ${known.get(id)}`));
                }
            };
            drawRelay([]);
            const fillRelay = async () => {
                try { drawRelay(await loadChannels(baseAcc())); } catch (e) { toast(`텔레그램 채널 목록을 못 받았습니다: ${e.message}`, 'error'); }
            };
            if (opts.telegram.length) fillRelay();   // (채널 목록은 계정마다 한 번만 받아 둠)
            const relayLoad = h('button', { class: 'btn btn-sm', type: 'button', on: { click: fillRelay } }, icon('rotate'), ' 채널 목록 불러오기');
            const relayField = field('임시 채널 (계정이 여럿일 때, 여러 개 고를 수 있음)', h('div', {}, relayBox, h('div', { class: 'toolbar' }, relayLoad)), '같은 채널에는 한 번에 한 계정씩만 올려서, 한 계정이 이 채널로 올리는 동안 다른 계정은 놀게 됩니다. '
                + '임시 채널을 고르면 놀고 있는 계정은 비어 있는 임시 채널(고른 순서대로)에 올린 뒤 이 채널로 옮기고(전달, 출처 숨김 - 다시 올리지 않아 금방) 임시 채널에서는 지웁니다. '
                + '임시 채널도 한 번에 한 계정씩이라, 임시 채널이 많을수록 여러 계정이 동시에 일합니다. 모든 계정이 임시 채널과 이 채널에 글을 쓸 수 있어야 합니다. 영상만 (음악은 그대로).');
            const capIn = h('textarea', { class: 'input', rows: '3', placeholder: '{name}\n\n{summary}' });
            capIn.value = r.caption || '{name}\n\n{summary}';
            const fillChannels = async () => {
                const keep = chSel.value;
                try {
                    const list = await loadChannels(baseAcc());
                    clear(chSel).append(opt('', '채널 고르기', !keep),
                        ...list.map((c) => opt(String(c.id), `${c.title}${c.kind === 'group' ? ' (그룹)' : ''}`, String(c.id) === keep, c.title)));
                } catch (e) { toast(`텔레그램 채널 목록을 못 받았습니다: ${e.message}`, 'error'); }
            };
            chSel.addEventListener('focus', fillChannels, { once: true });
            accSel.addEventListener('change', () => { clear(chSel).append(opt('', '채널 고르기', true)); fillChannels(); fillAlt(); fillRelay(); });
            fillAlt();
            const test = h('button', { class: 'btn btn-sm', title: '저장한 뒤에 쓰세요', on: { click: async () => {
                try { const t = await post('api/tgup/test', { rule: row.id }); toast(`"${t.title}"을(를) 올리기 시작합니다. 진행 상태에서 보세요.`); }
                catch (e) { toast(e.message, 'error', 6000); }
            } } }, icon('paper-plane'), ' 가장 최근 것 하나 올려 보기');
            const testNote = h('span', { class: 'muted', text: '테스트 업로드는 원본을 삭제하지 않습니다' });
            const del = h('button', { class: 'btn btn-sm', on: { click: () => {
                if (!confirm(`규칙 "${row.label().text}"을(를) 지울까요? (저장해야 반영됩니다)`)) return;
                const i = rows.indexOf(row);
                rows.splice(i, 1); card.remove();
                selectTab(rows[Math.min(i, rows.length - 1)] || 'common');
            } } }, icon('trash'), ' 이 규칙 지우기');
            const plexField = field('Plex 라이브러리', plexSel);
            const shyField = field('샤이니 라이브러리', shySel, '샤이니가 새로 찾은 영상을 올립니다. 샤이니에 보이는 파일 경로를 이 서버에서도 읽을 수 있어야 합니다. 규칙을 켠 뒤에 들어온 것부터 올리며, 샤이니가 아직 훑고 있는 라이브러리는 스캔이 끝난 뒤에 켜는 것이 좋습니다.');
            const folderField = field('폴더', h('div', { class: 'toolbar mirror-folder-row' }, folderIn, pickBtn),
                '[고르기]에서 rclone 드라이브를 고르거나, rclone mount로 붙인 폴더(/로 시작) 또는 rclone 원격 "이름:경로"를 적으세요. 하위 폴더까지 봅니다.'
                + (opts.rclone_note ? ` (${opts.rclone_note})` : ''));
            const encText = h('span', { class: 'muted' });
            const burnText = h('span', {});
            const musicNote = h('p', { class: 'muted', text: '음악 파일(mp3·flac·m4a·ogg·opus 등)을 그대로 올립니다 (인코딩 없음). 캡션은 파일 안의 태그'
                + '(없으면 "아티스트/앨범 (연도)/01 곡" 폴더 이름)로 곡 제목·아티스트·앨범·트랙·디스크·장르·작곡·작사·편곡·앨범ID를 "이름: 값" 줄로 적고 '
                + '(YMPlayer 텔레그램 음악 채널이 읽음), 텔레그램 오디오 정보와 앨범 아트(파일 안 그림 또는 cover.jpg)도 붙입니다. '
                + '같은 이름의 가사(.lrc)가 있으면 곡 뒤에 파일로 올리고, 앨범 폴더별·파일 이름 순서(트랙 순)로 올립니다.' });
            const ytNote = h('p', { class: 'muted', text: '[유튜브·X 보내기] 탭에 넣은 유튜브 영상·재생목록과 X 게시물 영상 링크를 yt-dlp로 받아 이 채널에 올립니다 '
                + '(아래 화질 이하의 mp4 우선, 한국어 자막이 있으면 같이). 다 올리면 받은 파일은 지웁니다.'
                + (data.ytdlp ? '' : ' ⚠ 서버에 yt-dlp가 없습니다 - 설치 폴더에서 venv/bin/pip install yt-dlp') });
            const tvNote = h('p', { class: 'muted', text: '[TV 녹화] 탭에서 이 규칙을 골라 녹화(예약·지금 녹화·매회 녹화)한 방송을 다 녹화하면 이 채널에 올립니다 '
                + '(아래 화질 이하의 텔레그램에서 바로 재생되는 H.264/AAC mp4로 인코딩, 크면 나눠서). 다 올리면 녹화 파일은 지웁니다 (TV 녹화 설정에서 남기기).' });
            const existRow = h('label', { class: 'check' }, existIn, ' 처음 켤 때 폴더에 이미 있는 곡도 올리기 (끄면 켠 뒤 새로 생긴 곡만)');
            const videoOnly = [];
            const syncKind = () => {
                const music = kindSel.value === 'music';
                const tv = kindSel.value === 'tv';
                const yt = ['youtube', 'ytlist'].includes(kindSel.value) || tv;   // (TV 녹화도 유튜브처럼 폴더를 고르지 않고 자막을 기다리지 않음)
                const folder = kindSel.value === 'folder' || music;
                const shy = kindSel.value === 'shyni';
                tvNote.classList.toggle('hidden', !tv);
                videoOnly.forEach((el) => el.classList.toggle('hidden', music));
                relayField.classList.toggle('hidden', music);
                musicNote.classList.toggle('hidden', !music);
                ytNote.classList.toggle('hidden', kindSel.value !== 'youtube');
                playlistField.classList.toggle('hidden', kindSel.value !== 'ytlist');
                playlistNote.classList.toggle('hidden', kindSel.value !== 'ytlist');
                playlistExistRow.classList.toggle('hidden', kindSel.value !== 'ytlist');
                modeRow.classList.toggle('hidden', music || yt);   // (유튜브는 자막을 기다리지 않음 - 받은 한국어 자막 입히기만)
                syncMode();
                test.classList.toggle('hidden', yt);
                existRow.classList.toggle('hidden', !music);
                cloudRow.classList.toggle('hidden', music || yt);   // (Plex·샤이니·폴더 영상 규칙만)
                delSrcRow.classList.toggle('hidden', yt);   // (유튜브·TV는 받은·녹화한 파일을 원래 지움)
                testNote.classList.toggle('hidden', yt);
                plexField.classList.toggle('hidden', folder || yt || shy);
                shyField.classList.toggle('hidden', !shy);
                folderField.classList.toggle('hidden', !folder);
                capHint.textContent = tv ? '{name} 프로그램 제목 · {channel} 채널 · {date} 방송 날 · {time} 시작 시각 · {summary} 설명 (편성표)'
                    : yt ? '{name} 영상 제목(X는 글 첫 줄) · {uploader} 유튜브 채널(X는 작성자) · {date} 올린 날 · {url} 주소 · {summary} 설명'
                    : '{name} 제목(영화 "제목 (연도)", 에피소드 "작품 S01E02 - 제목") · {summary} 줄거리 · {title} {year} {show} {season} {episode} {code} {genres} {tags}(#장르) {library} {filename}';
                const wantCap = tv ? TV_CAPTION : yt ? YT_CAPTION : '{name}\n\n{summary}';
                if (!capIn.value.trim() || [YT_CAPTION, TV_CAPTION, '{name}\n\n{summary}'].includes(capIn.value)) capIn.value = wantCap;
                encText.textContent = folder || shy || yt ? '보다 높은 영상은 용량과 상관없이 줄여서, 텔레그램에서 바로 재생되는 H.264/AAC mp4로 올림 (이미 그 모양이면 그대로)'
                    : '보다 높은 영상은 용량과 상관없이 줄여서 H.264 mp4로 다시 인코딩해 올림';
                burnText.textContent = folder || shy || yt ? ' 자막 파일(SRT 등)이나 파일 안의 자막을 화면에 입혀 인코딩 (텔레그램 앱에서도 자막이 보임)'
                    : ' 영상 안에 자막이 없으면 외부 자막을 화면에 입혀 다시 인코딩 (텔레그램 앱에서도 자막이 보임)';
            };
            kindSel.addEventListener('change', syncKind);
            const heightRow = h('div', { class: 'mirror-wait' }, h('span', { class: 'muted', text: '화질:' }), heightSel, encText);
            // 자막: 크게 두 가지 - [자막 없이 바로 올리기] (자막이 필요 없는 채널) / [자막 기다리기] (그때만 대기 시간·자막 입혀 인코딩)
            const modeName = `subs-mode-${r.id || Math.random().toString(36).slice(2)}`;
            const modeNow = h('input', { type: 'radio', name: modeName, value: 'now', checked: r.wait_subs === false });
            const modeWait = h('input', { type: 'radio', name: modeName, value: 'wait', checked: r.wait_subs !== false });
            const waitRow = h('div', { class: 'mirror-wait' }, h('span', { class: 'muted', text: '대기 시간: 최대' }), minIn,
                h('span', { class: 'muted', text: '분 (0이면 자막이 생길 때까지 계속. 파일 안에 한국어 자막(소프트 자막)이 있으면 기다리지 않고 바로, 하드섭은 진행 상태에서 [지금 올리기])' }));
            const burnRow = h('label', { class: 'check', title: '다시 인코딩하느라 시간이 걸립니다.' }, burnIn, burnText);
            const waitBox = h('div', { class: 'mirror-subs-wait' }, waitRow, h('div', { class: 'mirror-wait' }, h('span', { class: 'muted', text: '인코딩:' }), burnRow));
            const directNote = h('p', { class: 'field-hint', text: '자막을 기다리지 않고 자막 판별(글자 읽기·LLM)도 하지 않습니다. 그때 있는 자막(옆 자막 파일 > 파일 안의 자막)은 위 체크박스가 켜져 있으면 화면에 입히고, 끄면 입히지 않고 자막 파일만 같이 올립니다. 화질 줄이기·mp4(H.264/AAC) 바꾸기·나누기는 그대로 합니다.' });
            const directBox = h('div', { class: 'mirror-subs-wait' }, directNote);   // [자막 없이 바로 올리기]의 하위 조건 (자막 입히기 체크박스)
            const modeRow = h('div', { class: 'mirror-subs' },
                h('span', { class: 'field-label', text: '자막' }),
                h('label', { class: 'check' }, modeNow, ' 자막 없이 바로 올리기', h('span', { class: 'muted', text: ' (자막을 기다리지 않음)' })),
                directBox,
                h('label', { class: 'check' }, modeWait, ' 자막 기다리기'),
                waitBox);
            const syncMode = () => {
                const yt = kindSel.value === 'youtube' || kindSel.value === 'ytlist' || kindSel.value === 'tv';
                waitBox.classList.toggle('hidden', !modeWait.checked);
                directBox.classList.toggle('hidden', yt || kindSel.value === 'music' || !modeNow.checked);
                // 자막 입히기 체크박스: 유튜브는 자막 칸 아래, 바로 올리기는 그 설명 아래, 자막 기다리기는 대기 칸 안
                if (yt) modeRow.after(burnRow); else if (modeNow.checked) directBox.prepend(burnRow); else waitBox.lastChild.append(burnRow);
                burnRow.classList.toggle('hidden', kindSel.value === 'music' || kindSel.value === 'tv');
            };
            modeNow.addEventListener('change', syncMode);
            modeWait.addEventListener('change', syncMode);
            const capRow = field('캡션', capIn, ' ');
            const capHint = capRow.querySelector('.field-hint') || capRow.appendChild(h('p', { class: 'field-hint' }));
            videoOnly.push(heightRow, capRow, cloudRow);
            const card = h('div', { class: 'mirror-rule' },
                h('div', { class: 'toolbar' }, h('label', { class: 'check' }, enabledIn, ' 켜기'), kindSel),
                h('div', { class: 'row-2 mirror-pick' }, plexField, shyField, folderField, playlistField, field('올릴 텔레그램 계정 · 채널', h('div', { class: 'toolbar' }, opts.telegram.length > 1 || (r.tg && r.tg !== 'tg') ? accSel : null, chSel))),
                musicNote, ytNote, playlistNote, playlistExistRow, tvNote, existRow, heightRow, cloudRow, delSrcRow,
                altField, relayField,
                modeRow, capRow,
                h('div', { class: 'toolbar' }, test, testNote, del));
            syncKind();
            const row = { id: r.id, get: () => {
                const [plex, section] = plexSel.value.split('|');
                const shy = kindSel.value === 'shyni';
                return { id: row.id, enabled: enabledIn.checked, kind: kindSel.value, folder: folderIn.value.trim(),
                    height: Number(heightSel.value), plex, section, shyni: shy ? shySel.value : '',
                    section_title: kindSel.value === 'ytlist' ? '유튜브 재생목록' : (((shy ? shySel : plexSel).selectedOptions[0] || {}).dataset || {}).name || '',
                    playlist: kindSel.value === 'ytlist' ? playlistIn.value.trim() : '',
                    tg: baseAcc(), tg_auto: accSel.value === 'auto', channel: chSel.value, channel_title: ((chSel.selectedOptions[0] || {}).dataset || {}).name || '', caption: capIn.value,
                    wait_subs: modeWait.checked, wait_min: Math.max(0, Math.round(Number(minIn.value) || 0)),
                    burn_subs: burnIn.checked, skip_cloud: cloudIn.checked, delete_src: delSrcIn.checked,
                    tg_alt: Object.entries(altChecks).filter(([, c]) => c.checked).map(([k]) => k),
                    upload_existing: kindSel.value === 'ytlist' ? playlistExistIn.checked : existIn.checked,
                    relay_channels: Object.entries(relayChecks).filter(([, x]) => x.c.checked).map(([k]) => k),
                    relay_titles: Object.fromEntries(Object.entries(relayChecks).filter(([, x]) => x.c.checked).map(([k, x]) => [k, x.title])) };
            } };
            // 탭 이름: 올릴 채널 이름 (없으면 종류·폴더·라이브러리)
            row.card = card;
            row.label = () => {
                const ch = chSel.value ? (((chSel.selectedOptions[0] || {}).dataset || {}).name || chSel.value) : '';
                const kind = KIND_NAME[kindSel.value] || kindSel.value;
                const src = kindSel.value === 'plex' ? (((plexSel.selectedOptions[0] || {}).dataset || {}).name || '')
                    : kindSel.value === 'shyni' ? (((shySel.selectedOptions[0] || {}).dataset || {}).name || '')
                    : ['folder', 'music'].includes(kindSel.value) ? folderIn.value.trim().replace(/\/+$/, '').split(/[/:]/).pop() : '';
                const text = ch || src || `새 규칙 (${kind})`;
                return { text: text.length > 24 ? `${text.slice(0, 23)}…` : text, title: `${kind}${src ? ` · ${src}` : ''}${ch ? ` → ${ch}` : ''}`, off: !enabledIn.checked };
            };
            card.addEventListener('change', drawTabs);
            rows.push(row);
            rulesBox.appendChild(card);
            if (r.channel && opts.telegram.length) fillChannels();
        };
        st.rules.forEach(addRule);
        rows.forEach((x) => x.card.classList.add('hidden'));

        const save = h('button', { class: 'btn btn-accent' }, icon('check'), ' 저장');
        save.addEventListener('click', async () => {
            const bad = rows.find((x) => !x.get().channel);   // 채널을 안 고른 규칙 - 그 탭을 열어 보여 줌
            if (bad) { selectTab(bad); toast(`규칙 "${bad.label().text}"의 텔레그램 채널을 골라 주세요.`, 'error', 6000); return; }
            const badList = rows.find((x) => x.get().kind === 'ytlist' && !x.get().playlist);
            if (badList) { selectTab(badList); toast(`규칙 "${badList.label().text}"의 유튜브 재생목록 주소를 넣어 주세요.`, 'error', 6000); return; }
            const badLib = rows.find((x) => x.get().kind === 'shyni' && !x.get().shyni);
            if (badLib) { selectTab(badLib); toast(`규칙 "${badLib.label().text}"의 샤이니 라이브러리를 골라 주세요.`, 'error', 6000); return; }
            save.disabled = true;
            try {
                const r = await post('api/tgup/settings', { interval: Number(intervalIn.value), max_gb: Number(maxSel.value), max_gb_v: 1, encoder: encSel.value,
                    cpu_preset: presetSel.value, encode_priority: prioSel.value, hw_decode: hwDecIn.checked, mount_direct: mountIn.checked, hours: hoursSel.value, encode_slots: Number(slotsSel.value), upload_parallel: Number(parSel.value),
                    exclude: excludeIn.value.split('\n').map((x) => x.trim()).filter(Boolean), rules: rows.map((x) => x.get()),
                    hardsub_llm: { enabled: llmOn.checked, url: llmUrl.value.trim(), model: llmModel.value.trim(), auto: llmAuto.checked },
                    ...(llmKey.value.trim() ? { hardsub_llm_key: llmKey.value.trim() } : {}) });
                r.settings.rules.forEach((x, i) => { if (rows[i]) rows[i].id = x.id; });
                toast('저장했습니다. 새 규칙은 지금 있는 것 다음부터 올립니다.', 'success', 5000);
            } catch (e) { toast(e.message, 'error', 6000); } finally { save.disabled = false; }
        });
        const warn = [];
        if (!opts.telegram.length) warn.push(h('p', { class: 'muted error' }, '텔레그램 계정에 로그인해야 올릴 수 있습니다 → ',
            h('a', { href: '#account', on: { click: (e) => { e.preventDefault(); showTab('account'); } } }, '텔레그램 계정')));
        if (!opts.plex.length) warn.push(h('p', { class: 'field-hint', text: 'Plex 규칙을 쓰려면 .env에 PLEX_URL과 PLEX_TOKEN을 넣고 다시 시작하세요 (드라이브 감시의 Plex 설정과 같은 값). rclone 드라이브 · 폴더 규칙은 그대로 쓸 수 있습니다.' }));
        opts.plex.filter((p) => p.error).forEach((p) => warn.push(h('p', { class: 'muted error', text: p.error })));
        if (!(opts.shyni || {}).on) warn.push(h('p', { class: 'field-hint', text: '샤이니 규칙을 쓰려면 .env에 SHYNI_URL과 SHYNI_TOKEN을 넣고 다시 시작하세요.' }));
        if ((opts.shyni || {}).error) warn.push(h('p', { class: 'muted error', text: opts.shyni.error }));
        if (!data.ffmpeg) warn.push(h('p', { class: 'muted error', text: '서버에 ffmpeg/ffprobe가 없습니다 - 인코딩·나눠 올리기를 못 합니다 (sudo apt install ffmpeg).' }));
        // 디스코드 알림 (올림·실패·건너뜀) - 서버: tgup/notify.py
        const nt = data.notify || {};
        const hookIn = h('input', { class: 'input', value: nt.webhook || '', placeholder: 'https://discord.com/api/webhooks/…', autocomplete: 'off' });
        const botIn = h('input', { class: 'input', type: 'password', placeholder: nt.has_bot_token ? '저장됨 (바꿀 때만 입력)' : '봇 토큰 (웹훅 대신 쓸 때)', autocomplete: 'off' });
        const chIn = h('input', { class: 'input', inputmode: 'numeric', value: nt.channel_id || '', placeholder: '채널 ID' });
        const okIn = h('input', { type: 'checkbox', checked: nt.ok !== false });
        const failIn = h('input', { type: 'checkbox', checked: nt.fail !== false });
        const skipIn = h('input', { type: 'checkbox', checked: !!nt.skip });
        const notifyBody = (action) => ({ action, webhook: hookIn.value.trim(), bot_token: botIn.value.trim(), channel_id: chIn.value.trim(),
            ok: okIn.checked, fail: failIn.checked, skip: skipIn.checked });
        const notifyBtn = (action, label, ic, cls) => h('button', { class: `btn ${cls || ''}`, on: { click: async (e) => {
            const btn = e.currentTarget; btn.disabled = true;
            try { await post('api/tgup/notify', notifyBody(action)); toast(action === 'test' ? '시험 알림을 보냈습니다. 디스코드를 보세요.' : '알림 설정을 저장했습니다.', 'success'); }
            catch (err) { toast(err.message, 'error', 6000); } finally { btn.disabled = false; }
        } } }, icon(ic), label);
        const notifyCard = h('div', { class: 'src-card' },
            h('h3', { class: 'pane-title' }, h('i', { class: 'fa-brands fa-discord' }), ' 디스코드 알림'),
            h('p', { class: 'field-hint', text: '올리기가 끝나거나 실패하면 디스코드로 알립니다. 디스코드 채널 설정 > 연동 > 웹후크에서 만든 주소를 넣거나, 봇 토큰과 채널 ID를 넣으세요 (둘 다 있으면 웹훅).' }),
            field('웹훅 주소', hookIn),
            h('div', { class: 'row-2' }, field('봇 토큰', botIn), field('채널 ID', chIn)),
            h('div', { class: 'toolbar' }, h('span', { class: 'muted', text: '알릴 것:' }), h('label', { class: 'check' }, okIn, ' 올림'),
                h('label', { class: 'check' }, failIn, ' 실패'), h('label', { class: 'check' }, skipIn, ' 건너뜀 (이미 올린 파일·너무 큰 파일 등)')),
            h('div', { class: 'toolbar' }, notifyBtn('save', ' 알림 저장', 'check', 'btn-accent'), notifyBtn('test', ' 시험 알림 보내기', 'paper-plane')));
        const commonCard = h('div', { class: 'rule-common' },
            h('p', { text: '고른 Plex 라이브러리에 새 동영상(영화·에피소드)이 들어오거나, 고른 rclone 드라이브 폴더에 새 동영상이 올라오면 '
                + '로그인해 둔 텔레그램 계정으로 고른 채널에 올립니다. 규칙을 처음 저장할 때 이미 있던 것은 올리지 않고 그 뒤에 들어온 것부터 올립니다. '
                + '텔레그램 앱에서 바로 재생되는 mp4(H.264/AAC)로 올리고, 한도를 넘는 파일은 "이름_0000.mp4", "이름_0001.mp4"…로 나눠 올립니다. '
                + '네트워크 드라이브의 원본은 이 서버로 먼저 복사(자막 파일도 같이)한 뒤 인코딩합니다.' }),
            ...warn,
            h('div', { class: 'row-2' }, field('확인 간격 (분)', intervalIn, '2~1440'), field('파일 크기 한도', maxSel, '넘는 파일은 같은 길이로 나눠 올립니다 (ffmpeg 필요).')),
            h('div', { class: 'row-2' }, field('인코더', encSel, '그래픽 카드로 인코딩하면 CPU보다 몇 배 빠릅니다. 자동은 이 서버에서 실제로 되는 것을 골라 쓰고, 실패하면 CPU로 다시 합니다.'),
                field('CPU 인코딩 빠르기', presetSel, 'CPU로 할 때만. 빠를수록 같은 화질에 파일이 조금 커집니다.')),
            h('div', { class: 'row-2' }, field('올리기 시간대', hoursSel, '받기·인코딩·올리기를 이 시간에만 합니다. 새 항목 찾기는 늘 하고, 쌓아 두었다가 이 시간에 올립니다.'),
                field('동시 인코딩 개수', slotsSel, '계정이 여럿이면 올리기는 계정마다 동시에 하지만, 인코딩은 CPU·그래픽 카드를 많이 써서 이만큼만 동시에 합니다. 나머지는 "인코딩 차례 기다리는 중".')),
            h('div', { class: 'row-2' }, field('인코딩 우선순위', prioSel, '인코딩이 너무 느리면 "조금 낮게", 그래도 느리면 "보통"(CPU·디스크를 다른 프로그램과 같은 순위로 - 인코딩하는 동안 Plex 재생 변환 등이 느려질 수 있음).'),
                field('그래픽 카드로 원본 풀기', h('label', { class: 'check' }, hwDecIn, ' 하드웨어 인코더(Intel·NVIDIA)를 쓸 때 원본 디코딩도 그래픽 카드로 (CPU를 크게 아낌)'),
                    '그래픽 카드가 그 코덱을 못 풀면 저절로 CPU로 풉니다. 문제가 있으면 끄세요.')),
            field('rclone 마운트 원본', h('label', { class: 'check' }, mountIn, ' 서버로 복사하지 않고 마운트에서 바로 처리 (인코딩이 필요 없으면 바로 올리고, 필요하면 읽으며 인코딩)'),
                '복사 시간과 원본 크기만큼의 임시 공간을 아낍니다. 바로 읽다 실패하면 그 파일만 복사해서 다시 하고, 인코딩 없이 나눠 올려야 하는 큰 파일은 복사합니다. 끄면 예전처럼 늘 먼저 복사합니다.'),
            field('업로드 동시 조각 수', parSel, '파일을 512KB 조각으로 나눠 텔레그램에 연결 여러 개로 동시에 올립니다 (같은 회선에서 보통 몇 배 빠름). '
                + '텔레그램이 속도를 늦추면(속도 제한 감지) 그 계정은 자동으로 1로. 너무 크게 하면 일반 계정은 요청 제한에 더 자주 걸릴 수 있습니다.'),
            field('제외할 파일 (정규식, 한 줄에 하나)', excludeIn, '파일 이름·제목·경로에 맞으면 올리지 않고 최근 기록에 "제외"로 남깁니다. 예: S101, S201, Featurettes 폴더 아래는 (?i)(^|[\\\\/])featurettes[\\\\/] (대소문자 무시는 (?i)를 앞에).'),
            llmBox);
        commonBox = [commonCard, notifyCard];
        clear(pane).append(h('div', { class: 'src-card' },
            ruleTabs,
            commonCard,
            rulesBox,
            h('div', { class: 'toolbar' }, h('button', { class: 'btn', on: { click: () => { addRule(); selectTab(rows[rows.length - 1]); } } }, icon('plus'), ' 규칙 추가'), save,
                h('span', { class: 'field-hint', text: '저장은 공통과 모든 규칙을 한꺼번에 저장합니다.' })),
            h('p', { class: 'field-hint', text: '올리려면 그 채널에 글을 쓸 수 있어야 합니다(채널 관리자). Plex 서버의 파일 경로가 이 컴퓨터에서 보이면(PLEX_PATH_MAP으로 바꿈) 그대로 쓰고, '
                + '아니면 Plex에서 data/tgup의 임시 폴더로 받은 뒤 올리고 지웁니다(파일 크기만큼 빈 공간 필요).' })), notifyCard);
        // 지난번에 보던 탭 (규칙 id 또는 순서)
        const prev = rulesTabSel;
        selectTab(prev === 'common' ? 'common' : rows.find((x) => x.id && x.id === prev) || rows[typeof prev === 'number' ? prev : -1] || 'common');
    }

    // ── 진행 상태 ──
    const fmtB = (n) => (n >= 1024 ** 3 ? `${(n / 1024 ** 3).toFixed(2)}GB` : `${Math.round(n / 1024 ** 2)}MB`);
    let statusTimer = 0;
    let statusFilter = 'all';   // 진행 상태: 전체 / 계정 id
    try { statusFilter = localStorage.getItem('tgup_status_filter') || 'all'; } catch (e) { /* 저장소를 못 쓰는 브라우저 */ }
    // 걸린 시간 "1시간 2분" / "3분 5초" / "40초"
    const fmtDur = (sec) => {
        sec = Math.max(0, Math.round(sec || 0));
        const hh = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60), ss = sec % 60;
        return hh ? `${hh}시간 ${mm}분` : mm ? `${mm}분 ${ss}초` : `${ss}초`;
    };
    // 단계별 시간 {받기, 인코딩, 나누기, 올리기, 대기} -> "받기 2분 · 인코딩 10분 · 올리기 3분"
    const fmtTimes = (t) => ['준비', '받기', '인코딩', '나누기', '올리기', '대기'].filter((k) => t && t[k] >= 1).map((k) => `${k} ${fmtDur(t[k])}`).join(' · ');
    // 진행 중 화면: 공정마다 한 줄 ("· 받기 4분 56초")
    const timeLines = (t) => ['준비', '받기', '인코딩', '나누기', '올리기', '대기'].filter((k) => t && t[k] >= 1).map((k) => `· ${k} ${fmtDur(t[k])}`);
    const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    // 진행률과 남은 시간: 인코딩은 ffmpeg 속도(영상 길이 기준 몇 배속), 받기·올리기·나누기는 이 화면이 본 진행 속도로
    const rateMemo = new Map();
    function progressInfo(key, c) {
        if (!c || !c.total) return null;
        const pct = Math.min(100, Math.max(0, (c.done / c.total) * 100));
        const left = Math.max(0, c.total - c.done);
        const sp = parseFloat(String(c.speed || ''));
        if (/인코딩|담는/.test(c.phase || '') && sp > 0) return { pct, eta: left / 1000 / sp };   // done·total은 영상 시간(ms)
        const now = Date.now() / 1000;
        let m = rateMemo.get(key);
        if (!m || m.phase !== c.phase || c.done < m.d) { m = { phase: c.phase, t: now, d: c.done }; rateMemo.set(key, m); }
        const dt = now - m.t;
        return { pct, eta: dt >= 4 && c.done > m.d ? left / ((c.done - m.d) / dt) : null };
    }
    // 취소·건너뛴 항목 다시 올리기 (최근 7일 / 30일 / 전체) - 이미 올린 같은 파일·같은 회차는 빼고 까닭을 보여 줌
    function againBox(s, pane) {
        if (!s.skipped) return null;
        const daysSel = h('select', { class: 'select' }, [['7', '최근 7일'], ['30', '최근 30일'], ['0', '전체']].map(([v, t]) => h('option', { value: v, text: t })));
        const go = h('button', { class: 'btn btn-sm', type: 'button' }, icon('rotate-left'), ' 다시 올리기');
        go.addEventListener('click', async () => {
            go.disabled = true;
            try {
                const r = await post('api/tgup/requeue', { days: Number(daysSel.value) });
                toast(`${r.queued.length}개를 다시 올릴 차례에 넣었습니다${r.excluded.length ? ` (${r.excluded.length}개는 이미 올라가 있어 뺌)` : ''}.`, 'success', 6000);
                if (r.excluded.length) {
                    modal('다시 올리지 않은 것', h('div', {}, r.excluded.slice(0, 200).map((x) => h('div', {}, h('b', { text: x.title }), h('span', { class: 'muted', text: ` - ${x.reason}` })))));
                }
            } catch (e) { toast(e.message, 'error'); } finally { go.disabled = false; }
            renderStatus(pane);
        });
        return h('div', { class: 'mirror-wait' }, h('span', { class: 'muted', text: `취소·건너뛴 항목 ${s.skipped}개:` }), daysSel, go,
            h('span', { class: 'muted', text: '이미 올린 같은 회차는 빼고 바로 올릴 차례에 넣습니다.' }));
    }

    async function renderStatus(pane) {
        clearTimeout(statusTimer);
        if (!pane.firstChild) pane.appendChild(loading());
        let s, d;
        try { d = await api('api/tgup'); s = d.status; } catch (e) { clear(pane).appendChild(h('p', { class: 'muted error', text: e.message })); return; }
        const cur = s.current;
        const now = Date.now() / 1000;
        const when = (t) => (t ? new Date(t * 1000).toLocaleString([], { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
        const chip = (cls, text) => h('span', { class: `mirror-chip ${cls}`, text });
        // 상태 칸: 지금 단계 문구(c.phase)대로 - 받는 중 / 자막 확인·준비 중 / 인코딩 대기 / 인코딩 중 / 잠시 멈춤 / 나누는 중 /
        // 올릴 차례 기다림 / 올리는 중 / 요청 제한으로 쉼. (예전엔 1단계는 모두 '준비 중'이라 인코딩 중인지 알 수 없었다)
        const stageChip = (l, c) => {
            const p = c.phase || '';
            if (/요청 제한|FLOOD/.test(p)) return ['wait', '요청 제한으로 쉼'];
            if (/계정·채널 차례/.test(p)) return ['wait', '올릴 차례 기다림'];
            if (l.stage === 'upload' || /올리는/.test(p)) return ['up', '올리는 중'];
            if (/인코딩 차례/.test(p)) return ['wait', '인코딩 대기'];
            if (/재생 중이라 잠시 멈춤/.test(p)) return ['wait', '잠시 멈춤'];
            if (/인코딩해 둔/.test(p)) return ['enc', '인코딩 끝'];
            if (/인코딩 중|담는 중/.test(p)) return ['enc', '인코딩 중'];
            if (/나누는/.test(p)) return ['run', '나누는 중'];
            if (/받는|복사/.test(p)) return ['run', '받는 중'];
            return ['run', '준비 중'];
        };
        const row = (title, status, subs, note, extra = null) => h('div', { class: 'mirror-row', role: 'row' },
            h('span', { class: 'mirror-title', title, text: title }), h('span', {}, status, extra), h('span', { class: 'mirror-subs' }, subs),
            h('span', { class: 'mirror-note muted', title: note, text: note }));
        const head = () => h('div', { class: 'mirror-row mirror-head', role: 'row' },
            h('span', { text: '제목' }), h('span', { text: '상태' }), h('span', { text: '자막' }), h('span', { text: '비고' }));
        const waitKeys = new Map((s.waiting || []).map((w) => [`${w.rule}/${w.key}`, w]));
        // 자막 칸: 자막 파일 없음 / 소프트 자막(영상 안) / 자막 파일 있음 / 화면에 입힘 (서버 값 "없음"·"파일 N개"·"소프트 자막"·"화면에 입힘"·"옮기지 못함")
        const subsTag = (raw) => {
            const v = String(raw || '');
            if (!v || v === '-') return v;
            const m = v.match(/^파일 (\d+)개$/);
            const [cls, text, tip] = m ? ['file', `자막 파일 ${m[1]}개`, '자막 파일 있음 - 영상과 함께 올림']
                : v === '없음' ? ['none', '자막 파일 없음', '자막 파일도, 영상 안의 자막(소프트 자막)도 없음']
                    : v === '소프트 자막' ? ['soft', '소프트 자막', '영상 파일 안에 자막 트랙이 들어 있음']
                        : v === '화면에 입힘' ? ['burn', '화면에 입힘', '자막을 영상에 입혀 인코딩함']
                            : v === '옮기지 못함' ? ['lost', '자막 옮기지 못함', '영상 안의 자막(소프트 자막)을 텔레그램용으로 옮기지 못함']
                                : ['other', v, ''];
            return h('span', { class: `subs-tag subs-${cls}`, title: tip, text });
        };
        const act = (w, action, label, ask, extra = {}) => h('button', { class: `btn btn-sm${action === 'cancel' ? ' danger' : ''}`, title: extra.title, on: { click: async (e) => {
            if (ask && !confirm(ask)) return;
            e.currentTarget.disabled = true;
            try {
                await post('api/tgup/item', { rule: w.rule, key: w.key, action, ...extra.body });
                if (action !== 'move') toast(action === 'upload' ? `"${w.title}"을(를) 지금 올립니다.` : action === 'cancel' ? `"${w.title}"을(를) 취소했습니다.`
                    : action === 'noencode' ? `"${w.title}"을(를) 인코딩 없이 올립니다 (영상 그대로).` : `"${w.title}"을(를) 뺐습니다.`);
            } catch (err) { toast(err.message, 'error'); }
            renderStatus(pane);
        } } }, label);
        const cancelBtn = (w, running) => act(w, 'cancel', '취소', running ? `지금 올리는 "${w.title}"을(를) 멈추고 취소할까요? (다시 올리지 않음)` : null);
        const accList = d.accounts || [];
        const accName = (id) => (accList.find((x) => x.id === id) || {}).title || id;
        const many = accList.length > 1 || Object.keys(s.accounts || {}).length > 1;
        // 계정 탭 (전체 / 계정마다) - 실제 처리는 계정마다 따로 도는 줄이라 계정별로 볼 수 있게
        const accIds = [...new Set([...accList.map((a) => a.id), ...Object.keys(s.accounts || {}).filter(Boolean)])];
        if (statusFilter !== 'all' && !accIds.includes(statusFilter)) statusFilter = 'all';
        const show = (tgs) => statusFilter === 'all' || (tgs || []).includes(statusFilter);
        // 계정 고르기 (그 항목을 올릴 계정을 직접) - 규칙대로면 놀고 있는 계정이 가져간다
        const assignSel = (q) => {
            if (accIds.length < 2) return null;
            const sel = h('select', { class: 'select select-sm', title: '올릴 계정 고르기 (계정에 문제가 있을 때 다른 계정으로)' },
                h('option', { value: '', text: '계정: 자동', selected: !q.pin }),
                ...accIds.map((id) => h('option', { value: id, text: `계정: ${accName(id)}`, selected: q.pin === id })));
            sel.addEventListener('change', async () => {
                try { await post('api/tgup/item', { rule: q.rule, key: q.key, action: 'assign', account: sel.value }); toast(sel.value ? `"${q.title}"을(를) ${accName(sel.value)} 계정으로 올립니다.` : '규칙대로(놀고 있는 계정) 올립니다.'); }
                catch (err) { toast(err.message, 'error'); }
                renderStatus(pane);
            });
            return sel;
        };
        const live = [];
        const shown = new Set();
        const lanes = s.lanes || (cur ? [{ tg: 'tg', current: cur }] : []);
        for (const l of lanes) {
            const c = l.current;
            if (!c) continue;
            shown.add(`${c.rule}/${c.key}`);
            if (l.stage === 'upload' ? !show([l.tg]) : statusFilter !== 'all') continue;
            const pct = c.total ? Math.min(100, (c.done / c.total) * 100) : 0;
            // 1단계(준비: 받기·자막·인코딩·나누기 - 계정과 상관없이) / 2단계(그 계정으로 텔레그램에 보내는 중)
            const prep = l.stage === 'prepare';
            // 줄마다 한 가지: 지금 하는 일 / 진행률·남은 시간 / 시작·지난 시간 / 공정별 걸린 시간 (한 줄에 하나씩)
            const prog = progressInfo(`${c.rule}/${c.key}`, c);
            const bytes = c.total && /올리는|받는|복사/.test(c.phase || '');
            const lines = [
                `${many && !prep ? `[${accName(l.tg)}] ` : ''}${c.phase}${c.speed && /인코딩|담는/.test(c.phase) ? ` · ${c.speed}` : ''}`,
                prog ? [`진행 ${prog.pct.toFixed(1)}%`, bytes ? `${fmtB(c.done)} / ${fmtB(c.total)}` : '',
                    prog.eta != null ? `남은 시간 약 ${fmtDur(prog.eta)} (${clock(Date.now() / 1000 + prog.eta)}쯤 끝)` : '남은 시간 계산 중'].filter(Boolean).join(' · ') : '',
                c.elapsed ? `시작 ${when(c.started)} · ${fmtDur(c.elapsed)} 지남` : '',
                ...timeLines(c.times),
            ].filter(Boolean);
            const [stCls, stText] = stageChip(l, c);
            const r = row(c.title, chip(stCls, stText), c.subs ? subsTag(c.subs) : '확인 중',
                lines.join('\n'),
                h('div', { class: 'cache-bar mirror-bar' }, h('div', { style: { width: `${pct}%` } })));
            r.lastChild.classList.add('mirror-lines');
            // [인코딩 없이 올리기]: 준비 중(인코딩·인코딩 대기 등)인 영상 - 영상은 그대로 복사, 소리만 AAC·mp4로, 크면 나눠서
            const noEnc = c.rule && prep && !c.no_encode && !/그대로 담는|나누는|올리는|계정·채널 차례|인코딩해 둔/.test(c.phase || '')
                ? act({ rule: c.rule, key: c.key, title: c.title }, 'noencode', '인코딩 없이 올리기',
                    `"${c.title}"을(를) 인코딩하지 않고 올릴까요?\n\n돌고 있는 인코딩(자막 입히기·화질 줄이기)을 멈추고 영상은 그대로 복사합니다. `
                    + '소리가 AAC가 아니면 AAC로 바꾸고, 크면 나눠서 올립니다. (자막 파일이 있으면 파일로 같이 올림)',
                    { title: '인코딩(자막 입히기·화질 줄이기) 없이 영상 그대로 - 소리 AAC·mp4로 담기와 나누기는 함' }) : null;
            if (c.rule) r.lastChild.append(h('span', { class: 'mirror-actions' }, noEnc, c.no_encode ? h('span', { class: 'chip', text: '인코딩 없이' }) : null,
                cancelBtn({ rule: c.rule, key: c.key, title: c.title }, true)));
            live.push(r);
        }
        let n = 0;
        for (const q of s.queue) {
            const k = `${q.rule}/${q.key}`;
            if (shown.has(k) || waitKeys.has(k)) continue;
            shown.add(k);
            n += 1;
            if (!show(q.tgs || [q.tg])) continue;
            const who = q.pin ? `${accName(q.pin)} (직접 고름)` : (q.tgs || [q.tg]).map(accName).join(' / ');
            const r = row(`${n}. ${q.title}`, chip('queue', '올릴 차례'), '확인 전',
                [many ? who : '', q.avoid && q.avoid.length ? `${q.avoid.map(accName).join(', ')}에서 문제 - 다른 계정이 이어 올림` : '',
                    q.added ? `${fmtDur(now - q.added)} 기다림` : ''].filter(Boolean).join(' · '));
            r.lastChild.append(h('span', { class: 'mirror-actions' },
                act(q, 'move', '⤒', null, { title: '맨 앞으로', body: { where: 'top' } }),
                act(q, 'move', '↑', null, { title: '위로', body: { where: 'up' } }),
                act(q, 'move', '↓', null, { title: '아래로', body: { where: 'down' } }),
                assignSel(q), cancelBtn(q)));
            live.push(r);
        }
        for (const [k, w] of waitKeys) {
            if (shown.has(k)) continue;
            const ruleTg = ((d.settings.rules || []).find((x) => x.id === w.rule) || {});
            if (!show([ruleTg.tg, ...(ruleTg.tg_alt || [])])) continue;
            // 자막 칸: 왜 기다리는지 ("영어 자막만", "그림 자막(PGS)만" - 파일 안의 자막이 한국어가 아니면 자막 파일을 기다린다)
            const r = row(w.title, chip('wait', '자막 기다림'), w.why ? h('span', { class: 'subs-tag subs-none', title: '파일 안에 한국어(또는 언어 표시 없는) 글자 자막이 없어 자막 파일을 기다림', text: w.why }) : subsTag('없음'), `${when(w.since)}부터 · ${fmtDur(now - w.since)} 기다림${ruleTg.wait_min ? ` (최대 ${fmtDur(ruleTg.wait_min * 60)})` : ''}`);
            const shotUrl = `api/tgup/shot?${new URLSearchParams({ rule: w.rule, key: w.key, v: w.shot || 0 })}`;
            const shot = w.shot ? h('img', { class: 'mirror-shot', src: shotUrl, alt: '', loading: 'lazy', title: '5분 간격 장면 (5·10·15분 … 누르면 크게)',
                on: { error: (e) => e.target.classList.add('failed'),
                    click: () => modal(`${w.title} - 5분 간격 장면 (5·10·15분 …)`, h('img', { class: 'mirror-shot-big', src: shotUrl, alt: '' })) } })
                : h('span', { class: `mirror-shot mirror-shot-wait${w.shot_error ? ' failed' : ''}`,
                    title: w.shot_error ? `장면을 뽑지 못했습니다 (6시간 뒤 다시): ${w.shot_error}` : '장면을 만드는 중 (잠시 뒤 나타남)' },
                icon(w.shot_error ? 'image' : 'hourglass-half'));
            r.firstChild.replaceWith(h('span', { class: 'mirror-title-shot' }, shot, h('span', { class: 'mirror-title', title: w.title, text: w.title })));
            if (w.llm) r.lastChild.prepend(h('span', { class: `subs-tag ${w.llm_go ? 'subs-burn' : 'subs-none'}`, title: 'LLM이 5분 간격 장면을 보고 판단 (설정: 규칙 탭 > 하드섭 자동 판단)', text: w.llm }));
            r.lastChild.append(h('span', { class: 'mirror-actions' }, act(w, 'upload', '지금 올리기'), act(w, 'drop', '빼기', `"${w.title}"을(를) 올리지 않고 뺄까요?`)));
            live.push(r);
        }
        for (const x of s.retry || []) {
            if (shown.has(`${x.rule}/${x.key}`)) continue;
            const ruleTg = ((d.settings.rules || []).find((y) => y.id === x.rule) || {});
            if (!show([ruleTg.tg, ...(ruleTg.tg_alt || [])])) continue;
            const r = row(x.title, chip('queue', '다시 시도 대기'), '', `${x.at > now ? `${when(x.at)}에` : '곧'} 다시 (${Math.max(1, x.tries)}/3)`);
            r.lastChild.append(h('span', { class: 'mirror-actions' }, assignSel(x), cancelBtn(x)));
            live.push(r);
        }
        const skipKind = (note) => (/^건너뜀: 중복/.test(note) ? ['skip', '중복 건너뜀'] : /^건너뜀: 제외/.test(note) ? ['skip', '제외'] : /^건너뜀/.test(note) ? ['skip', '건너뜀'] : null);
        const hist = s.history.filter((x) => show([x.tg])).map((x) => {
            const sk = skipKind(String(x.note || ''));
            const st = x.ok ? chip('ok', '완료') : x.handed ? chip('wait', '계정 넘김') : sk ? chip(sk[0], sk[1]) : chip('fail', '실패');
            return row(x.title, st, x.subs ? subsTag(x.subs) : (x.ok ? '' : '-'),
                [when(x.at), x.elapsed ? `걸린 시간 ${fmtDur(x.elapsed)}` : '', many && x.tg ? accName(x.tg) : '', x.channel ? `→ ${x.channel}` : '',
                    x.again ? '다시 올림' : '', x.handover && x.handover.length ? `${x.handover.map(accName).join(', ')}에서 넘겨받음` : '', fmtTimes(x.times),
                    x.queued_at && x.started && x.started - x.queued_at >= 60 ? `줄에서 ${fmtDur(x.started - x.queued_at)} 기다림` : '',
                    ...String(x.note || '').split(', ').filter((m) => m && !(x.subs && /^(자막 파일 \d+개 첨부|내장 자막|자막 없음|자막 입혀 인코딩)$/.test(m)))]
                    .filter(Boolean).join(' · '));
        });
        // 텔레그램 업로드 속도 (tgup/throttle.py): 지금 속도 · 평소 속도 · 최근 1시간 대기, 제한·느림이면 까닭
        const thrText = (t) => {
            if (!t) return '';
            const bits = [t.speed != null ? `지금 ${t.speed}MB/s` : '', t.baseline ? `평소 ${t.baseline}MB/s` : '',
                t.waits_1h ? `1시간 대기 ${t.waits_1h}번·${t.wait_sec_1h}초` : ''].filter(Boolean);
            return bits.join(' · ');
        };
        const thrChip = (t) => (t && t.state === 'limited' ? h('span', { class: 'mirror-chip fail', text: '텔레그램 속도 제한' })
            : t && t.state === 'slow' ? h('span', { class: 'mirror-chip wait', text: '느림 의심' }) : null);
        const thrWarn = Object.entries(s.accounts || {}).filter(([, a]) => a.throttle && a.throttle.state !== 'ok')
            .map(([id, a]) => h('p', { class: 'muted error', text: `⚠️ ${accName(id)}: ${a.throttle.note}` }));
        // 계정마다 지금 하는 것 · 기다리는 수 · 성공/실패 · 쉬는 중
        const accCards = many ? h('div', { class: 'tgup-accs' }, accIds.filter((id) => statusFilter === 'all' || id === statusFilter).map((id) => {
            const a = (s.accounts || {})[id] || {};
            const info = accList.find((x) => x.id === id) || {};
            return h('div', { class: `tgup-acc${a.down ? ' is-down' : ''}` },
                h('div', { class: 'tgup-acc-head' }, h('i', { class: 'fa-brands fa-telegram' }), h('b', { text: ` ${accName(id)}` }),
                    info.offline ? h('span', { class: 'mirror-chip wait', text: '연결 확인 안 됨', title: info.error || '' })
                        : info.authorized === false ? h('span', { class: 'mirror-chip fail', text: '로그인 안 됨' }) : null,
                    a.down ? h('span', { class: 'mirror-chip wait', text: '쉬는 중' }) : a.current ? h('span', { class: 'mirror-chip run', text: '올리는 중' }) : h('span', { class: 'mirror-chip ok', text: '놀고 있음' }),
                    thrChip(a.throttle)),
                thrText(a.throttle) ? h('div', { class: 'muted', text: `속도: ${thrText(a.throttle)}` }) : null,
                h('div', { class: 'muted', text: a.current ? `지금: ${a.current.title} - ${a.current.phase} (${fmtDur(a.current.elapsed)})` : '지금 하는 것 없음' }),
                a.down ? h('div', { class: 'muted error', text: `${a.down} - ${when(a.down_until)}까지 다른 계정이 올림` }) : null,
                h('div', { class: 'muted', text: `기다리는 것 ${a.queued || 0}개 · 완료 ${a.ok || 0} · 실패 ${a.fail || 0}${a.last ? ` · 마지막: ${a.last.title} (${a.last.ok ? '완료' : '실패/건너뜀'}, ${fmtDur(a.last.elapsed)})` : ''}` }));
        })) : null;
        const tabBar = many ? h('div', { class: 'tgup-subtabs', role: 'tablist' }, [['all', '전체'], ...accIds.map((id) => [id, accName(id)])].map(([id, t]) => {
            const a = (s.accounts || {})[id] || {};
            const count = id === 'all' ? '' : ` (${(a.queued || 0) + (a.current ? 1 : 0)})`;
            return h('button', { type: 'button', role: 'tab', class: statusFilter === id ? 'is-on' : '', on: { click: () => {
                statusFilter = id;
                try { localStorage.setItem('tgup_status_filter', id); } catch (e) { /* 무시 */ }
                renderStatus(pane);
            } } }, `${t}${count}`);
        })) : null;
        const nRules = (d.settings.rules || []).filter((r) => r.enabled).length;
        clear(pane).append(h('div', { class: 'src-card' },
            h('div', { class: 'toolbar' },
                h('span', { class: 'muted', text: `${accList.length > 1 ? `텔레그램 계정 ${accList.filter((x) => x.authorized).length}/${accList.length}개 로그인` : d.account && d.account.authorized ? `텔레그램 ${d.account.name || '로그인됨'}` : '텔레그램 로그인 안 됨'} · 켜진 규칙 ${nRules}개 · `
                    + `인코딩 ${s.encoding || 0}/${s.encode_slots || 1} · `
                    + (s.last_check ? `마지막 확인 ${new Date(s.last_check * 1000).toLocaleString()}` : '아직 확인 전') }),
                h('button', { class: 'btn btn-sm', on: { click: async () => { await post('api/tgup/check'); toast('지금 확인합니다.'); setTimeout(() => renderStatus(pane), 2000); } } }, icon('rotate-right'), ' 지금 확인')),
            s.error ? h('p', { class: 'muted error', text: s.error }) : null,
            ...(s.offline || []).map((o) => h('p', { class: 'muted error', text: `원본 드라이브 ${o.drive}에 닿지 못합니다 (${new Date(o.since * 1000).toLocaleTimeString()}부터, ${o.count}번) - `
                + 'rclone 마운트·네트워크 드라이브가 연결됐는지 확인하세요. 5분마다 다시 시도하며 실패로 세지 않습니다.'
                + (/^[A-Z]:$/.test(o.drive) ? ' (Windows: 드라이브를 다른 사용자·관리자 권한으로 붙였으면 이 프로그램에서 안 보일 수 있습니다)' : '') })),
            s.off_hours ? h('p', { class: 'muted', text: `지금은 올리기 시간대(${s.off_hours.replace('-', '시~')}시)가 아니라 쉬는 중 - 쌓아 두었다가 그 시간에 올립니다.` }) : null,
            ...thrWarn, tabBar, accCards,
            h('div', { class: 'mirror-live-head' }, h('h4', { text: `진행 (${live.length})${statusFilter !== 'all' ? ` - ${accName(statusFilter)}` : ''}` }),
                live.length > 1 && statusFilter === 'all' ? h('button', { class: 'btn btn-sm danger', on: { click: async (e) => {
                    if (!confirm(`진행 목록 ${live.length}개를 모두 취소할까요? (지금 올리는 것도 멈추고, 취소한 것은 다시 올리지 않음)`)) return;
                    e.currentTarget.disabled = true;
                    try { const r = await post('api/tgup/item', { action: 'cancel_all' }); toast(`${r.count}개를 취소했습니다.`); } catch (err) { toast(err.message, 'error'); }
                    renderStatus(pane);
                } } }, icon('ban'), ' 전체 취소') : null),
            live.length ? h('div', { class: 'mirror-table', role: 'table' }, head(), ...live) : h('p', { class: 'muted', text: '올릴 것이 없습니다.' }),
            h('p', { class: 'field-hint', text: '처리 순서: 새 영상 → 채널 중복 확인(작품·파일 이름·시즌·회차) → 제외 정규식 → 소프트 자막이면 바로 / 자막 파일은 정한 분만큼 기다림 → 놀고 있는 계정이 진행 목록 앞에서부터 올림. ↑↓로 순서를 바꾸고, 계정에 문제가 있으면 다른 계정을 고를 수 있습니다.' }),
            againBox(s, pane),
            h('h4', { text: '최근 기록' }),
            hist.length ? h('div', { class: 'mirror-table', role: 'table' }, head(), ...hist) : h('p', { class: 'muted', text: '아직 올린 것이 없습니다.' })));
        // 이 탭을 보는 동안만 새로 고친다 (올리는 중이면 2초, 아니면 15초마다 / 브라우저 탭이 가려져 있으면 쉼)
        const tick = () => { if (pane.hidden) return; if (document.hidden) { statusTimer = setTimeout(tick, 5000); return; } renderStatus(pane); };
        if (!pane.hidden) statusTimer = setTimeout(tick, cur || s.queue.length ? 2000 : 15000);
    }

    showTab((location.hash || '').slice(1) || 'status');
}());
