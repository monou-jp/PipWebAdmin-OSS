/**
 * Package details page: update, uninstall and switch versions.
 */
(function () {
    'use strict';

    var PWA = window.PWA;

    document.addEventListener('DOMContentLoaded', function () {
        var root = document.getElementById('package-details');
        if (!root) {
            return;
        }
        var name = root.getAttribute('data-name');
        var version = root.getAttribute('data-version');

        function disableAll(disabled) {
            root.querySelectorAll('button[data-action]').forEach(function (button) {
                if (!button.hasAttribute('data-perm-disabled')) {
                    button.disabled = disabled;
                }
            });
        }

        root.querySelectorAll('button:disabled').forEach(function (button) {
            button.setAttribute('data-perm-disabled', '');
        });

        function finish(data, redirectTo) {
            if (data.ok) {
                PWA.toastNext({status: 'success', title: data.message || '完了しました'});
                window.location.href = PWA.url(redirectTo);
            } else {
                disableAll(false);
            }
        }

        root.addEventListener('click', function (event) {
            var button = event.target.closest('button[data-action]');
            if (!button || button.disabled) {
                return;
            }
            var action = button.getAttribute('data-action');

            if (action === 'upgrade') {
                PWA.confirm({icon: 'upgrade', title: name + ' を更新しますか？',
                    message: '最新バージョンに更新します（pip install --upgrade）。', confirmText: '更新する'})
                    .then(function (ok) {
                        if (!ok) {
                            return;
                        }
                        disableAll(true);
                        PWA.runOperation('upgrade', name).then(function (data) {
                            finish(data, '/details/' + encodeURIComponent(name));
                        });
                    });
            } else if (action === 'uninstall') {
                PWA.confirmUninstall([name]).then(function (ok) {
                    if (!ok) {
                        return;
                    }
                    disableAll(true);
                    PWA.runOperation('uninstall', name).then(function (data) {
                        finish(data, '/');
                    });
                });
            } else if (action === 'install-version') {
                var spec = button.getAttribute('data-spec');
                var target = spec.split('==')[1];
                PWA.confirm({icon: 'download', title: name + ' を ' + target + ' に変更しますか？',
                    message: '現在のバージョン: ' + version + '\n変更後のバージョン: ' + target,
                    note: '古いバージョンに戻すと、他のパッケージとの互換性が失われる場合があります。',
                    confirmText: '変更する'})
                    .then(function (ok) {
                        if (!ok) {
                            return;
                        }
                        disableAll(true);
                        button.textContent = '';
                        button.appendChild(PWA.spinner());
                        button.appendChild(document.createTextNode('実行中'));
                        PWA.runOperation('install', spec).then(function (data) {
                            finish(data, '/details/' + encodeURIComponent(name));
                        });
                    });
            }
        });
    });
})();
