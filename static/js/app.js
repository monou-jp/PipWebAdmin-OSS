/**
 * PipWebAdmin - shared front-end code.
 *
 * - No framework and no build step (keeps CGI deployment simple).
 * - No inline scripts or event handler attributes (strict Content-Security-Policy).
 */
(function () {
    'use strict';

    function meta(name) {
        var el = document.querySelector('meta[name="' + name + '"]');
        return el ? el.getAttribute('content') : '';
    }

    var busyCount = 0;

    var PWA = window.PWA = {
        csrfToken: meta('csrf-token'),
        basePath: meta('base-path'),

        url: function (path) {
            return this.basePath + path;
        },

        /* ------------------------------------------------------------ */
        /* DOM helpers                                                   */
        /* ------------------------------------------------------------ */

        el: function (tag, attrs, children) {
            var node = document.createElement(tag);
            Object.keys(attrs || {}).forEach(function (key) {
                var value = attrs[key];
                if (value === null || value === undefined || value === false) {
                    return;
                }
                if (key === 'text') {
                    node.textContent = value;
                } else if (key === 'className') {
                    node.className = value;
                } else if (key.indexOf('on') === 0 && typeof value === 'function') {
                    node.addEventListener(key.slice(2), value);
                } else {
                    node.setAttribute(key, value === true ? '' : value);
                }
            });
            (children || []).forEach(function (child) {
                if (child === null || child === undefined || child === false) {
                    return;
                }
                node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
            });
            return node;
        },

        icon: function (name, cls) {
            var ns = 'http://www.w3.org/2000/svg';
            var svg = document.createElementNS(ns, 'svg');
            svg.setAttribute('class', 'icon' + (cls ? ' ' + cls : ''));
            svg.setAttribute('aria-hidden', 'true');
            var use = document.createElementNS(ns, 'use');
            use.setAttribute('href', '#i-' + name);
            svg.appendChild(use);
            return svg;
        },

        spinner: function (cls) {
            return PWA.el('span', {className: 'spinner' + (cls ? ' ' + cls : ''), 'aria-hidden': 'true'});
        },

        formatElapsed: function (ms) {
            var s = Math.floor(ms / 1000);
            return Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2);
        },

        /* ------------------------------------------------------------ */
        /* HTTP                                                          */
        /* ------------------------------------------------------------ */

        /** Resolves with {ok, status, data}; rejects only on network errors. */
        request: function (method, path, body) {
            var options = {
                method: method,
                credentials: 'same-origin',
                headers: {'Accept': 'application/json', 'X-CSRF-Token': PWA.csrfToken}
            };
            if (body !== undefined) {
                options.headers['Content-Type'] = 'application/json';
                options.body = JSON.stringify(body);
            }
            return fetch(PWA.url(path), options).then(function (response) {
                return response.json().catch(function () {
                    return {};
                }).then(function (data) {
                    if (response.status === 401) {
                        PWA.sessionExpired();
                    }
                    return {ok: response.ok, status: response.status, data: data};
                });
            }, function () {
                throw new Error('サーバーに接続できませんでした。ネットワークを確認してください。');
            });
        },

        /** GET returning data; rejects with an Error carrying the server message. */
        getJSON: function (path) {
            return PWA.request('GET', path).then(function (res) {
                if (!res.ok) {
                    throw new Error(res.data.error || ('HTTP ' + res.status));
                }
                return res.data;
            });
        },

        sessionExpired: function () {
            if (PWA._expiredShown) {
                return;
            }
            PWA._expiredShown = true;
            PWA.toast({
                status: 'error',
                title: 'ログインの有効期限が切れました',
                text: '再度ログインしてください。',
                actions: [{label: 'ログイン画面へ', onClick: function () {
                    window.location.href = PWA.url('/login');
                }}],
                sticky: true
            });
        },

        /* ------------------------------------------------------------ */
        /* Busy state (warn before leaving while pip is running)          */
        /* ------------------------------------------------------------ */

        busy: function (delta) {
            busyCount = Math.max(0, busyCount + delta);
            document.body.classList.toggle('is-busy', busyCount > 0);
        },

        /* ------------------------------------------------------------ */
        /* Toasts                                                        */
        /* ------------------------------------------------------------ */

        toast: function (opts) {
            var region = document.getElementById('toasts');
            var statusIcons = {success: 'check-circle', error: 'x-circle', info: 'info'};
            var node = PWA.el('div', {className: 'toast', role: 'status'});
            var timer = null;
            var startedAt = Date.now();

            function close() {
                clearInterval(timer);
                if (node.parentNode) {
                    node.parentNode.removeChild(node);
                }
            }

            function render(o) {
                node.className = 'toast ' + (o.status || 'info');
                node.textContent = '';
                clearInterval(timer);
                var status = o.status === 'running'
                    ? PWA.el('span', {className: 'status'}, [PWA.spinner()])
                    : PWA.el('span', {className: 'status'}, [PWA.icon(statusIcons[o.status] || 'info')]);
                var text = PWA.el('div', {className: 'toast-text', text: o.text || ''});
                var actions = PWA.el('div', {className: 'toast-actions'});
                (o.actions || []).forEach(function (action) {
                    actions.appendChild(PWA.el('button', {type: 'button', text: action.label, onclick: action.onClick}));
                });
                if (o.output) {
                    actions.appendChild(PWA.el('button', {
                        type: 'button', text: 'pip の出力を表示',
                        onclick: function () {
                            PWA.showOutput(o.title, o.output);
                        }
                    }));
                }
                node.appendChild(status);
                node.appendChild(PWA.el('div', {className: 'toast-body'}, [
                    PWA.el('div', {className: 'toast-title', text: o.title}),
                    text,
                    actions.childNodes.length ? actions : null
                ]));
                if (o.status !== 'running') {
                    node.appendChild(PWA.el('button', {
                        type: 'button', className: 'btn btn-ghost btn-icon btn-sm close', 'aria-label': '閉じる',
                        onclick: close
                    }, [PWA.icon('x', 'sm')]));
                }
                if (o.status === 'running') {
                    startedAt = o.startedAt || startedAt;
                    var base = o.text || '';
                    var tick = function () {
                        text.textContent = (base ? base + ' · ' : '') + PWA.formatElapsed(Date.now() - startedAt);
                    };
                    tick();
                    timer = setInterval(tick, 1000);
                } else if (!o.sticky) {
                    var delay = o.status === 'error' ? 12000 : 6000;
                    timer = setTimeout(close, delay);
                    node.addEventListener('mouseenter', function () {
                        clearTimeout(timer);
                    }, {once: true});
                }
            }

            render(opts);
            region.appendChild(node);
            return {update: render, close: close};
        },

        /** Show a toast after the next page load (e.g. after redirecting). */
        toastNext: function (opts) {
            try {
                window.sessionStorage.setItem('pwa-toast', JSON.stringify(opts));
            } catch (e) { /* storage unavailable: ignore */ }
        },

        /* ------------------------------------------------------------ */
        /* Dialogs                                                       */
        /* ------------------------------------------------------------ */

        _dialog: function (wide) {
            var dialog = PWA.el('dialog', {className: 'modal' + (wide ? ' wide' : '')});
            document.body.appendChild(dialog);
            dialog.addEventListener('close', function () {
                setTimeout(function () {
                    if (dialog.parentNode) {
                        dialog.parentNode.removeChild(dialog);
                    }
                }, 0);
            });
            dialog.addEventListener('click', function (event) {
                if (event.target === dialog) {
                    dialog.close('cancel');
                }
            });
            return dialog;
        },

        /**
         * opts: {title, message, confirmText, cancelText, danger, icon, list: [..], listTitle, note}
         * Resolves true when confirmed.
         */
        confirm: function (opts) {
            if (typeof HTMLDialogElement === 'undefined') {
                return Promise.resolve(window.confirm(opts.title + '\n\n' + (opts.message || '')));
            }
            return new Promise(function (resolve) {
                var dialog = PWA._dialog();
                var confirmBtn = PWA.el('button', {
                    type: 'submit', value: 'ok',
                    className: 'btn ' + (opts.danger ? 'btn-danger' : 'btn-primary'),
                    text: opts.confirmText || 'OK'
                });
                var list = null;
                if (opts.list && opts.list.length) {
                    list = PWA.el('div', {className: 'mt-2'}, [
                        opts.listTitle ? PWA.el('div', {className: 'label', text: opts.listTitle}) : null,
                        PWA.el('div', {className: 'chips'}, opts.list.map(function (item) {
                            return PWA.el('span', {className: 'chip', text: item});
                        }))
                    ]);
                }
                var note = null;
                if (opts.note) {
                    note = PWA.el('div', {className: 'alert alert-warning mt-2 mb-0'}, [
                        PWA.icon('alert'), PWA.el('div', {className: 'alert-body small', text: opts.note})
                    ]);
                }
                var form = PWA.el('form', {method: 'dialog'}, [
                    PWA.el('div', {className: 'modal-body'}, [
                        PWA.el('h2', {}, [
                            PWA.el('span', {className: 'icon-wrap' + (opts.danger ? ' danger' : '')},
                                [PWA.icon(opts.icon || (opts.danger ? 'trash' : 'info'))]),
                            opts.title
                        ]),
                        opts.message ? PWA.el('div', {className: 'message', text: opts.message}) : null,
                        list,
                        note
                    ]),
                    PWA.el('div', {className: 'modal-footer'}, [
                        PWA.el('button', {type: 'submit', value: 'cancel', className: 'btn', text: opts.cancelText || 'キャンセル'}),
                        confirmBtn
                    ])
                ]);
                dialog.appendChild(form);
                dialog.addEventListener('close', function () {
                    resolve(dialog.returnValue === 'ok');
                });
                dialog.showModal();
                confirmBtn.focus();
            });
        },

        showOutput: function (title, output) {
            if (typeof HTMLDialogElement === 'undefined') {
                window.alert(output);
                return;
            }
            var dialog = PWA._dialog(true);
            dialog.appendChild(PWA.el('form', {method: 'dialog'}, [
                PWA.el('div', {className: 'modal-body'}, [
                    PWA.el('h2', {}, [PWA.el('span', {className: 'icon-wrap'}, [PWA.icon('terminal')]), title || 'pip の出力']),
                    PWA.el('pre', {className: 'code-block', text: output || '（出力はありません）'})
                ]),
                PWA.el('div', {className: 'modal-footer'}, [
                    PWA.el('button', {type: 'submit', className: 'btn btn-primary', text: '閉じる'})
                ])
            ]));
            dialog.showModal();
        },

        /* ------------------------------------------------------------ */
        /* Package operations                                            */
        /* ------------------------------------------------------------ */

        /**
         * Run install / upgrade / uninstall through the JSON API with a progress toast.
         * kind: 'install' (target = requirement spec), 'upgrade' or 'uninstall' (target = name)
         * Resolves with the API response data (data.ok tells whether pip succeeded).
         */
        runOperation: function (kind, target, opts) {
            opts = opts || {};
            var labels = {install: 'インストール', upgrade: '更新', uninstall: '削除'};
            var label = labels[kind];
            var toast = opts.silent ? null : PWA.toast({
                status: 'running', title: target + ' を' + label + 'しています', text: opts.progressText || ''
            });
            var request = kind === 'install'
                ? PWA.request('POST', '/api/install', {spec: target})
                : PWA.request('POST', '/api/' + kind + '/' + encodeURIComponent(target), {});
            PWA.busy(1);
            return request.then(function (res) {
                var data = res.data || {};
                data.ok = res.ok && data.ok !== false;
                if (toast) {
                    if (data.ok) {
                        var version = data.version ? '（' + data.version + '）' : '';
                        toast.update({status: 'success', title: target + ' を' + label + 'しました' + version,
                            text: '', output: data.output});
                    } else {
                        toast.update({status: 'error', title: label + 'に失敗しました: ' + target,
                            text: data.error || data.message || ('HTTP ' + res.status), output: data.output});
                    }
                }
                return data;
            }, function (error) {
                if (toast) {
                    toast.update({status: 'error', title: label + 'に失敗しました: ' + target, text: error.message});
                }
                return {ok: false, error: error.message};
            }).then(function (data) {
                PWA.busy(-1);
                return data;
            });
        },

        /** Confirmation dialog for uninstalling; shows dependent packages. */
        confirmUninstall: function (names) {
            var single = names.length === 1;
            var dependents = single
                ? PWA.getJSON('/api/dependents/' + encodeURIComponent(names[0])).then(function (d) {
                    return d.required_by || [];
                }, function () {
                    return [];
                })
                : Promise.resolve([]);
            return dependents.then(function (requiredBy) {
                return PWA.confirm({
                    danger: true,
                    title: single ? names[0] + ' を削除しますか？' : names.length + ' 個のパッケージを削除しますか？',
                    message: single ? 'pip uninstall を実行してパッケージを削除します。' : '',
                    list: single ? null : names,
                    note: requiredBy.length
                        ? 'このパッケージは ' + requiredBy.join(', ') + ' から使用されています。削除するとそれらが動作しなくなる可能性があります。'
                        : null,
                    confirmText: '削除する'
                });
            });
        }
    };

    /* ---------------------------------------------------------------- */
    /* Global behaviour                                                  */
    /* ---------------------------------------------------------------- */

    window.addEventListener('beforeunload', function (event) {
        if (busyCount > 0) {
            event.preventDefault();
            event.returnValue = '';
        }
    });

    function closeMenus(except) {
        document.querySelectorAll('details.menu[open]').forEach(function (menu) {
            if (menu !== except) {
                menu.removeAttribute('open');
            }
        });
    }

    document.addEventListener('click', function (event) {
        var target = event.target;
        var action = target.closest('[data-action]');

        // Close menus when clicking outside or after choosing an item.
        var menu = target.closest('details.menu');
        if (!menu || target.closest('.menu-item')) {
            closeMenus(null);
        } else {
            closeMenus(menu);
        }

        if (!action) {
            return;
        }
        switch (action.getAttribute('data-action')) {
            case 'toggle-nav': {
                var open = !document.body.classList.contains('nav-open');
                document.body.classList.toggle('nav-open', open);
                action.setAttribute('aria-expanded', String(open));
                var backdrop = document.querySelector('.nav-backdrop');
                if (open && !backdrop) {
                    backdrop = PWA.el('div', {className: 'nav-backdrop', 'data-action': 'toggle-nav'});
                    document.body.appendChild(backdrop);
                } else if (!open && backdrop) {
                    backdrop.remove();
                }
                break;
            }
            case 'dismiss':
                action.closest('[data-dismissible]').remove();
                break;
            case 'history-back':
                window.history.back();
                break;
        }
    });

    // Menus use fixed positioning so they are not clipped by scroll containers (e.g. tables).
    function placeMenu(menu) {
        var list = menu.querySelector('.menu-list');
        var trigger = menu.querySelector('summary');
        if (!list || !trigger) {
            return;
        }
        var r = trigger.getBoundingClientRect();
        list.style.position = 'fixed';
        list.style.right = 'auto';
        var width = list.offsetWidth;
        var height = list.offsetHeight;
        var left = Math.max(8, Math.min(r.right - width, window.innerWidth - width - 8));
        var top = r.bottom + 4;
        if (top + height > window.innerHeight - 8 && r.top - height - 4 > 8) {
            top = r.top - height - 4;
        }
        list.style.left = left + 'px';
        list.style.top = top + 'px';
    }

    document.addEventListener('toggle', function (event) {
        var menu = event.target;
        if (menu.matches && menu.matches('details.menu') && menu.open) {
            placeMenu(menu);
        }
    }, true);

    window.addEventListener('scroll', function () {
        closeMenus(null);
    }, true);

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
            closeMenus(null);
            if (document.body.classList.contains('nav-open')) {
                document.querySelector('[data-action="toggle-nav"]').click();
            }
        }
        // "/" focuses the page's search box.
        var tag = (event.target.tagName || '').toLowerCase();
        if (event.key === '/' && tag !== 'input' && tag !== 'textarea' && tag !== 'select') {
            var search = document.querySelector('#package-filter, #package-query, #log-filter');
            if (search) {
                event.preventDefault();
                search.focus();
            }
        }
    });

    document.addEventListener('DOMContentLoaded', function () {
        // Classic form submissions: optional confirmation + busy state.
        document.querySelectorAll('form[method="post"]').forEach(function (form) {
            form.addEventListener('submit', function (event) {
                var message = form.getAttribute('data-confirm');
                if (message && !window.confirm(message)) {
                    event.preventDefault();
                    return;
                }
                form.querySelectorAll('button[type="submit"]').forEach(function (button) {
                    var busyText = button.getAttribute('data-busy-text');
                    // Disable after the submit event so the button value is still sent.
                    setTimeout(function () {
                        button.disabled = true;
                    }, 0);
                    if (busyText) {
                        button.textContent = '';
                        button.appendChild(PWA.spinner());
                        button.appendChild(document.createTextNode(busyText));
                    }
                });
            });
        });

        // Toast scheduled by the previous page.
        try {
            var pending = window.sessionStorage.getItem('pwa-toast');
            if (pending) {
                window.sessionStorage.removeItem('pwa-toast');
                PWA.toast(JSON.parse(pending));
            }
        } catch (e) { /* ignore */ }
    });

    // Re-enable buttons when coming back through the back/forward cache.
    window.addEventListener('pageshow', function (event) {
        if (event.persisted) {
            window.location.reload();
        }
    });
})();
