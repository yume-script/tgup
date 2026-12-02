/* web/shell.js - 화면 틀 (BOA shell.js 대신 - 사이드 메뉴 없이 위쪽 바 하나).
   테마, 위쪽 바(이름·버전·BOA로·설정·로그아웃), 로그인이 풀리면 로그인 화면으로, 설정 창(테마·비밀번호·MCP·사용자). */
(function () {
  'use strict';
  var THEMES = [['dark', '어둡게'], ['light', '밝게'], ['black', '검정'], ['navy', '남색'], ['auto', '시스템 따라']];
  var ACCENTS = [['amber', '호박'], ['blue', '파랑'], ['green', '초록'], ['purple', '보라'], ['red', '빨강'], ['pink', '분홍'], ['teal', '청록']];
  var THEME_KEY = 'bo_theme';   // (BOA와 같은 키 - 같은 주소에서 쓰던 테마를 그대로)

  function h(tag, attrs, children) {
    var el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === undefined || v === null || v === false) return;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k.slice(0, 2) === 'on') el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    });
    (children || []).forEach(function (c) {
      if (c === null || c === undefined || c === false) return;
      el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
    });
    return el;
  }
  function icon(name) { return h('i', { class: 'fa-solid fa-' + name }); }
  function readTheme() { try { return JSON.parse(localStorage.getItem(THEME_KEY) || '{}') || {}; } catch (e) { return {}; } }
  function applyTheme() {
    var t = readTheme();
    document.documentElement.setAttribute('data-theme', t.theme || 'dark');
    document.documentElement.setAttribute('data-accent', t.accent || 'amber');
  }
  function saveTheme(t) { try { localStorage.setItem(THEME_KEY, JSON.stringify(t)); } catch (e) { /* 저장소를 못 쓰는 브라우저 */ } applyTheme(); }
  applyTheme();

  // 파비콘: 강조색 동그라미에 구름 화살표
  (function () {
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#f5a524"/>'
      + '<path d="M20 44h26a10 10 0 0 0 1-20 14 14 0 0 0-27 4 8 8 0 0 0 0 16z" fill="#1b1b1f"/><path d="M32 30l-7 7h5v7h4v-7h5z" fill="#f5a524"/></svg>';
    var link = document.querySelector('link[rel="icon"]') || document.head.appendChild(h('link', { rel: 'icon' }));
    link.type = 'image/svg+xml';
    link.href = 'data:image/svg+xml,' + encodeURIComponent(svg);
  })();

  if (document.body.classList.contains('login-body')) return;   // 로그인 화면: 테마·파비콘만

  // 로그인이 풀리면(만료·비밀번호 변경·계정 삭제) API가 401 -> 로그인 화면으로
  if (window.fetch) {
    var rawFetch = window.fetch.bind(window);
    window.fetch = function () {
      return rawFetch.apply(null, arguments).then(function (res) {
        if (res.status === 401) location.href = 'login';
        return res;
      });
    };
  }
  function api(path, body) {
    return fetch(path, body === undefined ? { credentials: 'same-origin' } : { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok || d.success === false) throw new Error(d.error || 'HTTP ' + r.status);
          return d;
        });
      });
  }
  function toast(msg, kind) {
    var t = h('div', { class: 'shell-toast' + (kind ? ' ' + kind : ''), role: 'status', text: msg });
    document.body.appendChild(t);
    setTimeout(function () { t.remove(); }, 3000);
  }
  function modal(title, body) {
    var wrap;
    function close() { if (wrap) wrap.remove(); document.removeEventListener('keydown', onKey); }
    function onKey(ev) { if (ev.key === 'Escape') close(); }
    wrap = h('div', { class: 'modal', onclick: function (e) { if (e.target === wrap) close(); } }, [
      h('div', { class: 'modal-card', role: 'dialog', 'aria-label': title }, [
        h('div', { class: 'modal-head' }, [h('h3', { text: title }),
          h('button', { type: 'button', class: 'icon-btn', title: '닫기', 'aria-label': '닫기', onclick: close }, [icon('xmark')])]),
        h('div', { class: 'modal-body' }, [body])])]);
    document.body.appendChild(wrap);
    document.addEventListener('keydown', onKey);
    return { el: wrap, close: close };
  }

  // ── 위쪽 바 + 본문 감싸기 ──
  var ver = h('span', { class: 'brand-ver' });
  var boaLink = h('a', { class: 'shell-link', hidden: true, title: 'BookOasisAssistant 관리 화면', target: '_self' }, [icon('book-open'), ' BOA로']);
  var bar = h('header', { class: 'topbar shell-bar' }, [
    h('a', { class: 'brand', href: './' }, [h('span', { class: 'brand-mark shell-mark' }, [icon('cloud-arrow-up'), ver]),
      h('span', { class: 'brand-name', text: '텔레그램 자동 올리기' })]),
    h('span', { class: 'shell-gap' }),
    boaLink,
    h('button', { type: 'button', class: 'icon-btn', title: '설정', 'aria-label': '설정', onclick: openSettings }, [icon('gear')]),
    h('button', { type: 'button', class: 'icon-btn', title: '로그아웃', 'aria-label': '로그아웃', onclick: logout }, [icon('right-from-bracket')])]);
  var page = document.querySelector('main');
  if (page) {   // (BOA처럼 본문을 .main으로 감싼다 - 위쪽 바 높이만큼 내리고 안쪽 여백)
    var wrap = h('div', { class: 'main shell-main' });
    page.parentNode.insertBefore(wrap, page);
    wrap.appendChild(page);
    document.body.insertBefore(bar, wrap);
  }
  var me = null;
  api('api/info').then(function (d) {
    ver.textContent = d.version || '';
    me = d.user;
    if (d.boa_url) { boaLink.href = d.boa_url; boaLink.hidden = false; }
  }).catch(function () { /* 로그인이 풀렸으면 위에서 로그인 화면으로 */ });

  function logout() {
    api('api/auth/logout', {}).then(function () { location.href = 'login'; }).catch(function (e) { toast(e.message, 'error'); });
  }

  // ── 설정 창: 테마 / 비밀번호 / MCP / 사용자 ──
  function openSettings() {
    var body = h('div', { class: 'shell-settings' });
    var m = modal('설정', body);
    var t = readTheme();
    var themeSel = h('select', { onchange: function () { t.theme = themeSel.value; saveTheme(t); } },
      THEMES.map(function (x) { return h('option', { value: x[0], text: x[1] }); }));
    themeSel.value = t.theme || 'dark';
    var accentSel = h('select', { onchange: function () { t.accent = accentSel.value; saveTheme(t); } },
      ACCENTS.map(function (x) { return h('option', { value: x[0], text: x[1] }); }));
    accentSel.value = t.accent || 'amber';
    body.appendChild(h('h4', { text: '화면' }));
    body.appendChild(h('div', { class: 'shell-row' }, [h('label', {}, ['테마 ', themeSel]), h('label', {}, ['강조색 ', accentSel])]));

    var cur = h('input', { type: 'password', placeholder: '지금 비밀번호', autocomplete: 'current-password' });
    var nw = h('input', { type: 'password', placeholder: '새 비밀번호', autocomplete: 'new-password' });
    body.appendChild(h('h4', { text: '내 비밀번호 바꾸기' + (me ? ' (' + me.username + ')' : '') }));
    body.appendChild(h('div', { class: 'shell-row' }, [cur, nw, h('button', { type: 'button', class: 'btn', text: '바꾸기', onclick: function () {
      api('api/auth/password', { current: cur.value, new: nw.value }).then(function () { cur.value = nw.value = ''; toast('비밀번호를 바꿨습니다. 다른 기기의 로그인은 끊깁니다.', 'success'); })
        .catch(function (e) { toast(e.message, 'error'); });
    } })]));

    var mcpBox = h('div', {});
    body.appendChild(h('h4', { text: 'MCP (Claude·디스코드 봇 등에서 자동 올리기 상태 보기·설정 바꾸기)' }));
    body.appendChild(mcpBox);
    function drawMcp(d) {
      while (mcpBox.firstChild) mcpBox.removeChild(mcpBox.firstChild);
      var url = location.origin + location.pathname.replace(/[^/]*$/, '') + 'mcp';
      mcpBox.appendChild(h('p', { class: 'muted', text: d.enabled ? '켜짐 - 주소 ' + url + ', 헤더 Authorization: Bearer <토큰>' : '꺼짐' }));
      if (d.enabled) mcpBox.appendChild(h('input', { type: 'text', readonly: true, value: d.token, class: 'shell-token', onclick: function (e) { e.target.select(); } }));
      if (d.locked) { mcpBox.appendChild(h('p', { class: 'muted', text: 'MCP_TOKEN이 실제 환경변수로 정해져 있어 여기서 바꿀 수 없습니다.' })); return; }
      mcpBox.appendChild(h('div', { class: 'shell-row' }, [
        h('button', { type: 'button', class: 'btn', text: d.enabled ? '새 토큰 만들기' : '켜기 (토큰 만들기)', onclick: function () {
          api('api/mcp', { action: 'create' }).then(drawMcp).catch(function (e) { toast(e.message, 'error'); });
        } }),
        d.enabled ? h('button', { type: 'button', class: 'btn', text: '끄기', onclick: function () {
          api('api/mcp', { action: 'disable' }).then(drawMcp).catch(function (e) { toast(e.message, 'error'); });
        } }) : null]));
    }
    api('api/mcp').then(drawMcp).catch(function (e) { mcpBox.appendChild(h('p', { class: 'muted error', text: e.message })); });

    var usersBox = h('div', {});
    body.appendChild(h('h4', { text: '사용자' }));
    body.appendChild(usersBox);
    function drawUsers() {
      api('api/users').then(function (d) {
        while (usersBox.firstChild) usersBox.removeChild(usersBox.firstChild);
        (d.users || []).forEach(function (u) {
          usersBox.appendChild(h('div', { class: 'shell-row' }, [h('span', { class: 'shell-user', text: u.username }),
            me && u.username === me.username ? h('span', { class: 'muted', text: '(나)' }) : h('button', { type: 'button', class: 'btn', text: '지우기', onclick: function () {
              if (!confirm(u.username + ' 사용자를 지울까요?')) return;
              api('api/users/delete', { username: u.username }).then(drawUsers).catch(function (e) { toast(e.message, 'error'); });
            } })]));
        });
        var un = h('input', { type: 'text', placeholder: '아이디', autocomplete: 'off' });
        var pw = h('input', { type: 'password', placeholder: '비밀번호', autocomplete: 'new-password' });
        usersBox.appendChild(h('div', { class: 'shell-row' }, [un, pw, h('button', { type: 'button', class: 'btn', text: '더하기', onclick: function () {
          api('api/users', { username: un.value.trim(), password: pw.value }).then(function () { toast('사용자를 더했습니다.', 'success'); drawUsers(); })
            .catch(function (e) { toast(e.message, 'error'); });
        } })]));
      }).catch(function (e) { usersBox.appendChild(h('p', { class: 'muted error', text: e.message })); });
    }
    drawUsers();
    return m;
  }
})();
