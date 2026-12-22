/**
 * PipWebAdmin - common front-end behaviour.
 *
 * No inline scripts/handlers are used so that a strict Content-Security-Policy
 * can be applied. Page specific code lives in index.js / install.js.
 */
(function () {
    'use strict';

    var meta = function (name) {
        var el = document.querySelector('meta[name="' + name + '"]');
        return el ? el.getAttribute('content') : '';
    };

    window.PipWebAdmin = {
        csrfToken: meta('csrf-token'),
        basePath: meta('base-path'),

        /** Build an application URL that also works below a CGI script path. */
        url: function (path) {
            return this.basePath + path;
        },

        /** fetch() wrapper returning parsed JSON; rejects with a readable message. */
        getJSON: function (path) {
            return fetch(this.url(path), {
                credentials: 'same-origin',
                headers: {'Accept': 'application/json', 'X-CSRF-Token': this.csrfToken}
            }).then(function (response) {
                return response.json().catch(function () {
                    return {};
                }).then(function (data) {
                    if (!response.ok) {
                        throw new Error(data.error || ('HTTP ' + response.status));
                    }
                    return data;
                });
            });
        }
    };

    document.addEventListener('DOMContentLoaded', function () {
        // Confirmation dialogs: <form data-confirm="message">
        document.querySelectorAll('form').forEach(function (form) {
            form.addEventListener('submit', function (event) {
                var message = form.getAttribute('data-confirm');
                if (message && !window.confirm(message)) {
                    event.preventDefault();
                    return;
                }
                // Loading state: prevent double submission of long-running pip operations.
                form.querySelectorAll('button[type="submit"]').forEach(function (button) {
                    button.disabled = true;
                    var spinner = document.createElement('span');
                    spinner.className = 'spinner-border spinner-border-sm me-1';
                    spinner.setAttribute('aria-hidden', 'true');
                    button.textContent = ' 処理中...';
                    button.prepend(spinner);
                });
                document.body.classList.add('is-busy');
            });
        });

        document.querySelectorAll('[data-action="history-back"]').forEach(function (button) {
            button.addEventListener('click', function () {
                window.history.back();
            });
        });
    });

    // Restore buttons when the page is shown from the back/forward cache.
    window.addEventListener('pageshow', function (event) {
        if (event.persisted) {
            window.location.reload();
        }
    });
})();
