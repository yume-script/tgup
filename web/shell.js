/* web/shell.js - 화면 틀 (BOA shell.js와 같은 모양: 위쪽 바 + 왼쪽 사이드 메뉴).
   테마, 위쪽 바(메뉴 단추·이름·버전·위치), 사이드 메뉴(화면의 탭 + BOA로·설정·계정·로그아웃), 로그인이 풀리면 로그인 화면으로, 설정 창(테마·비밀번호·MCP·사용자). */
(function () {
  'use strict';
  var THEMES = [['dark', '어둡게'], ['light', '밝게'], ['black', '검정'], ['navy', '남색'], ['auto', '시스템 따라']];
  var ACCENTS = [['amber', '호박'], ['blue', '파랑'], ['green', '초록'], ['purple', '보라'], ['red', '빨강'], ['pink', '분홍'], ['teal', '청록']];
  var ACCENT_HEX = { amber: ['#e5a00d', '#141517'], blue: ['#3b82f6', '#ffffff'], green: ['#22c55e', '#06200f'],   // [바탕, 그림] - BOA와 같은 값
    purple: ['#a855f7', '#ffffff'], red: ['#ef4444', '#ffffff'], pink: ['#ec4899', '#ffffff'], teal: ['#14b8a6', '#032420'] };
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
    setFavicon(t.accent);
  }
  function saveTheme(t) { try { localStorage.setItem(THEME_KEY, JSON.stringify(t)); } catch (e) { /* 저장소를 못 쓰는 브라우저 */ } applyTheme(); }

  // 로고(로그인·위쪽 바): 색은 theme.css(.logo-bg/.logo-ink)가 강조색으로 칠한다. 아래 파비콘과 같은 그림
  var LOGO_SVG = '<svg class="logo" viewBox="0 0 64 64" aria-hidden="true"><rect class="logo-bg" width="64" height="64" rx="15"/>'
    + '<circle class="logo-ink" cx="27" cy="33" r="19"/><circle class="logo-bg" cx="37" cy="26" r="15.5"/>'
    + '<g class="logo-ink"><circle cx="33" cy="29.5" r="5"/><circle cx="39" cy="25" r="7"/><circle cx="45" cy="29.5" r="5"/>'
    + '<rect x="33" y="27" width="12" height="7.5"/></g></svg>';
  // 파비콘: 다른 앱(BOA·YMPlayer·빌리지)과 같은 초승달에 표식만 구름. 지금 강조색을 따른다 (web/icon-512.png도 같은 그림)
  function setFavicon(accent) {
    var c = ACCENT_HEX[accent] || ACCENT_HEX.amber;
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="15" fill="' + c[0] + '"/>'
      + '<circle cx="27" cy="33" r="19" fill="' + c[1] + '"/><circle cx="37" cy="26" r="15.5" fill="' + c[0] + '"/>'
      + '<g fill="' + c[1] + '"><circle cx="33" cy="29.5" r="5"/><circle cx="39" cy="25" r="7"/><circle cx="45" cy="29.5" r="5"/>'
      + '<rect x="33" y="27" width="12" height="7.5"/></g></svg>';
    var link = document.querySelector('link[rel="icon"]') || document.head.appendChild(h('link', { rel: 'icon' }));
    link.type = 'image/svg+xml';
    link.href = 'data:image/svg+xml,' + encodeURIComponent(svg);
  }
  applyTheme();

  if (document.body.classList.contains('login-body')) {   // 로그인 화면: 테마·파비콘·로고만
    var loginMark = document.querySelector('.login-brand .brand-mark');
    if (loginMark) loginMark.innerHTML = LOGO_SVG;
    return;
  }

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

  // ── 화면 틀 (BOA와 같은 모양): 위쪽 바(메뉴 단추·이름·위치) + 왼쪽 사이드 메뉴 + 본문 ──
  // 사이드 메뉴 항목은 화면의 탭 단추(.tgup-tabs [data-tab])에서 만든다 - 누르면 그 탭 단추를 눌러 준다 (탭 막대는 숨김)
  var ver = h('span', { class: 'brand-ver' });
  var mark = h('span', { class: 'brand-mark shell-mark' });
  mark.innerHTML = LOGO_SVG;
  mark.appendChild(ver);
  var crumbTab = h('b', { text: '' });
  var top = h('header', { class: 'topbar shell-bar' }, [
    h('button', { type: 'button', class: 'icon-btn menu-btn', title: '메뉴', 'aria-label': '메뉴',
      onclick: function () { document.body.classList.toggle('nav-open'); } }, [icon('bars')]),
    h('a', { class: 'brand', href: './' }, [mark,
      h('span', { class: 'brand-name', text: '텔레그램 자동 올리기' })]),
    h('div', { class: 'crumbs' }, [h('span', { text: '텔레그램 자동 올리기' }), h('span', { class: 'sep', text: '›' }), crumbTab])]);
  var tabBar = document.querySelector('.tgup-tabs');
  var tabBtns = tabBar ? Array.prototype.slice.call(tabBar.querySelectorAll('[data-tab]')) : [];
  function navIcon(btn) {   // 탭 단추 안의 Font Awesome 아이콘을 그대로
    var span = h('span', { class: 'app-icon', 'aria-hidden': 'true' });
    var ic = btn.querySelector('i');
    span.appendChild(ic ? ic.cloneNode(true) : icon('circle'));
    return span;
  }
  function openTab(tab, push) {
    var btn = tabBtns.filter(function (b) { return b.getAttribute('data-tab') === tab; })[0];
    if (!btn) return false;
    btn.click();
    if (push !== false) { try { history.replaceState(null, '', '#' + tab); } catch (e) { /* 무시 */ } }
    document.body.classList.remove('nav-open');
    window.scrollTo(0, 0);
    return true;
  }
  var items = h('div', { class: 'nav-items' });
  tabBtns.forEach(function (b) {
    var tab = b.getAttribute('data-tab');
    var link = h('a', { class: 'nav-link', href: '#' + tab, 'data-tab': tab }, [navIcon(b), h('span', { text: b.textContent.trim() })]);
    link.addEventListener('click', function (ev) {
      if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey) return;   // 새 탭으로 열기는 그대로
      if (openTab(tab)) ev.preventDefault();
    });
    items.appendChild(link);
  });
  var boaLink = h('a', { class: 'nav-link', hidden: true, title: 'BookOasisAssistant 관리 화면' },
    [h('span', { class: 'app-icon', 'aria-hidden': 'true' }, [icon('book-open')]), h('span', { text: 'BOA로' })]);
  var who = h('div', { class: 'who' }, [h('b', { text: '' }), h('span', { text: '' })]);
  var avatar = h('span', { class: 'avatar', text: 'A' });
  var nav = h('nav', { id: 'nav', class: 'sidebar', 'aria-label': '메뉴' }, [
    h('div', { class: 'nav-group' }, [h('div', { class: 'nav-head', text: '텔레그램 자동 올리기' }), items]),
    h('div', { class: 'nav-footer' }, [
      boaLink,
      h('a', { class: 'nav-link', href: '#', onclick: function (ev) { ev.preventDefault(); document.body.classList.remove('nav-open'); openSettings(); } },
        [h('span', { class: 'app-icon', 'aria-hidden': 'true' }, [icon('gear')]), h('span', { text: '설정' })]),
      h('div', { class: 'nav-account' }, [avatar, who,
        h('button', { type: 'button', class: 'icon-btn', title: '로그아웃', 'aria-label': '로그아웃', onclick: logout }, [icon('right-from-bracket')])])])]);
  var scrim = h('div', { class: 'nav-scrim', onclick: function () { document.body.classList.remove('nav-open'); } });
  var page = document.querySelector('main');
  if (page) {   // (BOA처럼 본문을 .main으로 감싼다 - 위쪽 바 높이·사이드 메뉴 너비만큼 비우고 안쪽 여백)
    var wrap = h('div', { class: 'main shell-main' });
    page.parentNode.insertBefore(wrap, page);
    wrap.appendChild(page);
    document.body.insertBefore(top, wrap);
    document.body.insertBefore(nav, wrap);
    document.body.insertBefore(scrim, wrap);
  }
  document.body.classList.add('has-sidebar');
  // 선택 표시: 탭이 바뀌면(화면 안의 다른 단추로 바뀐 경우 포함) 메뉴와 위쪽 위치도 따라간다
  function syncActive() {
    var on = tabBar && tabBar.querySelector('.is-on, .active');
    var tab = on ? on.getAttribute('data-tab') : '';
    items.querySelectorAll('.nav-link').forEach(function (a) {
      var act = a.getAttribute('data-tab') === tab;
      a.classList.toggle('active', act);
      if (act) { a.setAttribute('aria-current', 'page'); crumbTab.textContent = a.textContent; } else a.removeAttribute('aria-current');
    });
  }
  if (tabBar && window.MutationObserver) {
    new MutationObserver(syncActive).observe(tabBar, { subtree: true, attributes: true, attributeFilter: ['class'] });
  }
  window.addEventListener('hashchange', function () {
    var tab = decodeURIComponent((location.hash || '').slice(1));
    if (tab) openTab(tab, false);
  });
  setTimeout(syncActive, 0);
  var me = null;
  api('api/info').then(function (d) {
    ver.textContent = d.version || '';
    me = d.user;
    if (me) { who.firstChild.textContent = me.username; who.lastChild.textContent = '관리자'; avatar.textContent = (me.username || 'A').charAt(0).toUpperCase(); }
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
