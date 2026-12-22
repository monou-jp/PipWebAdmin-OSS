/**
 * Install page: search suggestions, package preview, version choice and installation.
 */
(function () {
    'use strict';

    var PWA = window.PWA;

    // "uvicorn[standard]>=0.20" -> {name: "uvicorn", extras: "[standard]", specifier: ">=0.20"}
    function parseSpec(value) {
        var spec = value.replace(/\s+/g, '');
        var match = /^([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(\[[^\]]*\])?(.*)$/.exec(spec);
        if (!match) {
            return null;
        }
        return {spec: spec, name: match[1], extras: match[2] || '', specifier: match[3] || ''};
    }

    document.addEventListener('DOMContentLoaded', function () {
        var form = document.getElementById('search-form');
        var input = document.getElementById('package-query');
        var list = document.getElementById('suggestions');
        var preview = document.getElementById('preview');
        var tips = document.getElementById('install-tips');
        var parts = {
            loading: document.getElementById('preview-loading'),
            error: document.getElementById('preview-error'),
            content: document.getElementById('preview-content'),
            running: document.getElementById('install-running'),
            result: document.getElementById('install-result')
        };
        var versionSelect = document.getElementById('pv-version');
        var installButton = document.getElementById('install-btn');
        var specHelp = document.getElementById('pv-spec-help');

        var current = null;      // package info from the API
        var requested = null;    // parsed spec typed by the user
        var activeIndex = -1;
        var searchTimer = null;
        var searchSeq = 0;

        /* -------------------------------------------------------------- */
        /* Suggestions                                                     */
        /* -------------------------------------------------------------- */

        function closeSuggestions() {
            list.hidden = true;
            list.textContent = '';
            activeIndex = -1;
            input.setAttribute('aria-expanded', 'false');
            input.removeAttribute('aria-activedescendant');
        }

        function highlight(name, term) {
            var i = name.toLowerCase().indexOf(term.toLowerCase());
            if (i < 0) {
                return [name];
            }
            return [name.slice(0, i), PWA.el('mark', {text: name.slice(i, i + term.length)}), name.slice(i + term.length)];
        }

        function renderSuggestions(results, term) {
            list.textContent = '';
            activeIndex = -1;
            if (!results.length) {
                closeSuggestions();
                return;
            }
            results.forEach(function (name, i) {
                list.appendChild(PWA.el('li', {
                    id: 'sugg-' + i, role: 'option', 'aria-selected': 'false', 'data-value': name
                }, [PWA.icon('package', 'sm'), PWA.el('span', {}, highlight(name, term))]));
            });
            list.hidden = false;
            input.setAttribute('aria-expanded', 'true');
        }

        function moveActive(delta) {
            var items = list.querySelectorAll('li[role="option"]');
            if (!items.length) {
                return;
            }
            activeIndex = (activeIndex + delta + items.length) % items.length;
            items.forEach(function (item, i) {
                item.setAttribute('aria-selected', String(i === activeIndex));
            });
            items[activeIndex].scrollIntoView({block: 'nearest'});
            input.setAttribute('aria-activedescendant', items[activeIndex].id);
        }

        function choose(value) {
            input.value = value;
            closeSuggestions();
            loadPreview(value);
        }

        input.addEventListener('input', function () {
            clearTimeout(searchTimer);
            var parsed = parseSpec(input.value.trim());
            var term = parsed && !parsed.extras && !parsed.specifier ? parsed.name : '';
            if (term.length < 2) {
                closeSuggestions();
                return;
            }
            searchTimer = setTimeout(function () {
                var seq = ++searchSeq;
                list.hidden = false;
                list.textContent = '';
                list.appendChild(PWA.el('li', {className: 'hint'}, [PWA.spinner(), '候補を検索しています...']));
                PWA.getJSON('/api/search?q=' + encodeURIComponent(term)).then(function (data) {
                    if (seq === searchSeq) {
                        renderSuggestions(data.results || [], term);
                    }
                }, function () {
                    if (seq === searchSeq) {
                        closeSuggestions();
                    }
                });
            }, 250);
        });

        input.addEventListener('keydown', function (event) {
            if (event.key === 'ArrowDown') {
                event.preventDefault();
                moveActive(1);
            } else if (event.key === 'ArrowUp') {
                event.preventDefault();
                moveActive(-1);
            } else if (event.key === 'Escape') {
                closeSuggestions();
            } else if (event.key === 'Enter' && activeIndex >= 0) {
                event.preventDefault();
                choose(list.querySelectorAll('li[role="option"]')[activeIndex].getAttribute('data-value'));
            }
        });

        input.addEventListener('blur', function () {
            setTimeout(closeSuggestions, 150);
        });

        list.addEventListener('mousedown', function (event) {
            var item = event.target.closest('li[role="option"]');
            if (item) {
                event.preventDefault();
                choose(item.getAttribute('data-value'));
            }
        });

        form.addEventListener('submit', function (event) {
            event.preventDefault();
            closeSuggestions();
            loadPreview(input.value.trim());
        });

        document.querySelectorAll('[data-example]').forEach(function (button) {
            button.addEventListener('click', function () {
                input.value = button.getAttribute('data-example');
                loadPreview(input.value);
            });
        });

        /* -------------------------------------------------------------- */
        /* Preview                                                         */
        /* -------------------------------------------------------------- */

        function show(part) {
            preview.hidden = false;
            tips.hidden = true;
            Object.keys(parts).forEach(function (key) {
                parts[key].hidden = key !== part && !(part === 'running' && key === 'content') &&
                    !(part === 'result' && key === 'content');
            });
            if (part === 'running' || part === 'result') {
                parts.content.querySelector('.card-footer').hidden = true;
            } else {
                parts.content.querySelector('.card-footer').hidden = false;
            }
        }

        function setText(id, value) {
            var node = document.getElementById(id);
            var target = node.querySelector('span') || node;
            target.textContent = value || '';
            node.hidden = !value;
        }

        function loadPreview(value) {
            requested = parseSpec(value || '');
            if (!requested) {
                if (value) {
                    show('error');
                    document.getElementById('preview-error-text').textContent =
                        '「' + value + '」は有効なパッケージ名ではありません。';
                }
                return;
            }
            history.replaceState(null, '', '?name=' + encodeURIComponent(requested.spec));
            show('loading');
            PWA.getJSON('/api/package_info?name=' + encodeURIComponent(requested.name)).then(function (info) {
                current = info;
                renderPreview();
                show('content');
            }, function (error) {
                show('error');
                document.getElementById('preview-error-text').textContent = error.message;
            });
        }

        function renderPreview() {
            var info = current;
            document.getElementById('pv-name').textContent = info.name;
            document.getElementById('pv-summary').textContent = info.summary || '説明はありません。';
            var installed = document.getElementById('pv-installed');
            installed.hidden = !info.installed_version;
            installed.textContent = info.installed_version ? 'インストール済み ' + info.installed_version : '';
            document.getElementById('pv-updatable').hidden = !info.update_available;
            setText('pv-latest', info.latest_version ? '最新 ' + info.latest_version : '');
            setText('pv-license', info.license && info.license.length < 60 ? info.license : '');
            setText('pv-python', info.requires_python ? 'Python ' + info.requires_python : '');
            var home = document.getElementById('pv-home');
            home.hidden = !(info.home_page && /^https?:\/\//.test(info.home_page));
            if (!home.hidden) {
                home.href = info.home_page;
            }
            document.getElementById('pv-pypi').href = info.pypi_url;
            var warning = document.getElementById('pv-python-warning');
            warning.hidden = info.python_supported !== false;
            document.getElementById('pv-python-warning-text').textContent =
                '最新版は Python ' + info.requires_python + ' が必要ですが、このサーバーは Python ' + info.python_version +
                ' です。pip は対応する古いバージョンを自動的に選びます。特定のバージョンを指定する場合は対応状況を確認してください。';
            document.getElementById('result-details').href = PWA.url('/details/' + encodeURIComponent(info.name));

            // Version choices. Values are complete requirement specs.
            versionSelect.textContent = '';
            var base = info.name + requested.extras;
            if (requested.specifier) {
                versionSelect.appendChild(PWA.el('option', {value: base + requested.specifier,
                    text: '指定どおり（' + requested.specifier + '）'}));
            }
            (info.versions.length ? info.versions : [info.latest_version]).forEach(function (v, i) {
                if (!v) {
                    return;
                }
                var label = v + (i === 0 ? '（最新）' : '') + (v === info.installed_version ? ' - インストール済み' : '');
                versionSelect.appendChild(PWA.el('option', {value: base + '==' + v, text: label, 'data-version': v}));
            });
            if (!versionSelect.options.length) {
                versionSelect.appendChild(PWA.el('option', {value: base, text: '最新'}));
            }
            updateInstallButton();
        }

        function updateInstallButton() {
            var option = versionSelect.options[versionSelect.selectedIndex];
            var version = option ? option.getAttribute('data-version') : null;
            var installed = current.installed_version;
            var label = 'インストール';
            var disabled = false;
            if (installed && version === installed) {
                label = 'インストール済み';
                disabled = true;
            } else if (installed && version) {
                var idx = current.versions.indexOf(version);
                var cur = current.versions.indexOf(installed);
                label = cur >= 0 && idx > cur ? 'ダウングレード' : (idx === 0 ? '最新版に更新' : 'このバージョンに変更');
            }
            installButton.lastChild.textContent = label;
            installButton.disabled = disabled;
            specHelp.hidden = false;
            specHelp.textContent = '実行するコマンド: pip install ' + option.value;
        }

        versionSelect.addEventListener('change', updateInstallButton);

        /* -------------------------------------------------------------- */
        /* Install                                                         */
        /* -------------------------------------------------------------- */

        document.getElementById('install-form').addEventListener('submit', function (event) {
            event.preventDefault();
            var spec = versionSelect.value;
            var startedAt = Date.now();
            var elapsed = document.getElementById('running-elapsed');
            document.getElementById('running-text').textContent = spec + ' をインストールしています...';
            show('running');
            var timer = setInterval(function () {
                elapsed.textContent = PWA.formatElapsed(Date.now() - startedAt);
            }, 1000);
            elapsed.textContent = '0:00';
            input.disabled = true;

            PWA.runOperation('install', spec, {silent: true}).then(function (data) {
                clearInterval(timer);
                input.disabled = false;
                var alertBox = document.getElementById('result-alert');
                alertBox.className = 'alert mb-1 ' + (data.ok ? 'alert-success' : 'alert-danger');
                alertBox.querySelector('use').setAttribute('href', data.ok ? '#i-check-circle' : '#i-x-circle');
                document.getElementById('result-title').textContent = data.ok
                    ? current.name + (data.version ? ' ' + data.version : '') + ' をインストールしました'
                    : 'インストールに失敗しました';
                document.getElementById('result-text').textContent = data.ok
                    ? (data.message || '') : (data.error || data.message || '');
                document.getElementById('result-details').hidden = !data.ok;
                var output = document.getElementById('result-output');
                output.textContent = data.output || '（出力はありません）';
                output.hidden = data.ok;
                document.getElementById('result-output-btn').hidden = !data.output;
                show('result');
                if (data.ok) {
                    current.installed_version = data.version || current.installed_version;
                }
            });
        });

        document.getElementById('result-output-btn').addEventListener('click', function () {
            var output = document.getElementById('result-output');
            output.hidden = !output.hidden;
        });

        document.getElementById('result-again').addEventListener('click', function () {
            preview.hidden = true;
            tips.hidden = false;
            input.value = '';
            history.replaceState(null, '', location.pathname);
            input.focus();
        });

        if (input.value.trim()) {
            loadPreview(input.value.trim());
        } else {
            input.focus();
        }
    });
})();
