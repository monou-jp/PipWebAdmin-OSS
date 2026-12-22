/**
 * Package list page: latest-version lookup, update check and filtering.
 *
 * The update check is driven by the browser (one request per package) so it
 * also works on CGI hosting, where no background process can survive a request.
 */
(function () {
    'use strict';

    var PWA = window.PipWebAdmin;

    function rows() {
        return Array.prototype.slice.call(document.querySelectorAll('tr[data-package-name]'));
    }

    function setVersion(row, data) {
        var cell = row.querySelector('.version-cell');
        var latest = cell.querySelector('.latest-version');
        var badge = cell.querySelector('.update-badge');
        latest.textContent = data.latest_version;
        row.setAttribute('data-latest', data.latest_version);
        if (data.update_available && !badge) {
            badge = document.createElement('span');
            badge.className = 'badge bg-danger ms-1 update-badge';
            badge.textContent = '更新可能';
            cell.appendChild(badge);
        } else if (!data.update_available && badge) {
            badge.remove();
        }
    }

    function lookup(row, refresh) {
        var name = row.getAttribute('data-package-name');
        var installed = row.getAttribute('data-package-version');
        var query = '/api/package_versions?package_name=' + encodeURIComponent(name) +
            '&installed=' + encodeURIComponent(installed) + (refresh ? '&refresh=1' : '');
        return PWA.getJSON(query).then(function (data) {
            setVersion(row, data);
            return true;
        }).catch(function () {
            row.querySelector('.latest-version').textContent = '取得失敗';
            return false;
        });
    }

    /** Run tasks with limited concurrency; onProgress(done, total, item). */
    function runQueue(items, worker, concurrency, onProgress) {
        var index = 0, done = 0, failed = 0;
        return new Promise(function (resolve) {
            if (!items.length) {
                resolve({done: 0, failed: 0});
                return;
            }
            function next() {
                if (index >= items.length) {
                    return;
                }
                var item = items[index++];
                worker(item).then(function (ok) {
                    done++;
                    if (!ok) {
                        failed++;
                    }
                    if (onProgress) {
                        onProgress(done, items.length, item);
                    }
                    if (done === items.length) {
                        resolve({done: done, failed: failed});
                    } else {
                        next();
                    }
                });
            }
            for (var i = 0; i < Math.min(concurrency, items.length); i++) {
                next();
            }
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        var button = document.getElementById('check-updates-btn');
        var section = document.getElementById('update-progress-section');
        var bar = document.getElementById('update-progress-bar');
        var title = document.getElementById('update-status-title');
        var text = document.getElementById('update-status-text');
        var filter = document.getElementById('package-filter');

        function progress(percent) {
            bar.style.width = percent + '%';
            bar.textContent = percent + '%';
            bar.parentElement.setAttribute('aria-valuenow', percent);
        }

        // 1) Fill in unknown latest versions in the background (uses the server cache).
        var unknown = rows().filter(function (row) {
            return !row.getAttribute('data-latest');
        });
        runQueue(unknown, function (row) {
            return lookup(row, false);
        }, 2);

        // 2) Manual update check: refresh every package from the package index.
        if (button) {
            button.addEventListener('click', function () {
                var all = rows();
                if (!all.length) {
                    return;
                }
                button.disabled = true;
                section.classList.remove('d-none');
                bar.classList.remove('bg-danger');
                bar.classList.add('progress-bar-animated');
                title.textContent = 'アップデートを確認中...';
                progress(0);
                runQueue(all, function (row) {
                    return lookup(row, true);
                }, 3, function (done, total, row) {
                    progress(Math.round(done / total * 100));
                    text.textContent = row.getAttribute('data-package-name') + ' を確認しました (' + done + '/' + total + ')';
                }).then(function (result) {
                    var updatable = document.querySelectorAll('.update-badge').length;
                    bar.classList.remove('progress-bar-animated');
                    title.textContent = 'アップデートチェック完了';
                    text.textContent = result.done + '個のパッケージを確認しました。更新可能: ' + updatable + '個' +
                        (result.failed ? '（取得失敗: ' + result.failed + '個）' : '');
                    if (result.failed) {
                        bar.classList.add('bg-danger');
                    }
                    button.disabled = false;
                });
            });
        }

        // 3) Client-side filter.
        if (filter) {
            filter.addEventListener('input', function () {
                var term = filter.value.trim().toLowerCase();
                rows().forEach(function (row) {
                    var match = row.getAttribute('data-package-name').toLowerCase().indexOf(term) !== -1;
                    row.classList.toggle('d-none', !match);
                });
            });
        }
    });
})();
