/**
 * Package list: filtering, sorting, latest-version lookup, single and bulk operations.
 */
(function () {
    'use strict';

    var PWA = window.PWA;

    document.addEventListener('DOMContentLoaded', function () {
        var card = document.getElementById('packages-card');
        if (!card) {
            return;
        }
        var tbody = document.querySelector('#package-table tbody');
        var filterInput = document.getElementById('package-filter');
        var checkButton = document.getElementById('check-updates');
        var upgradeAllButton = document.getElementById('upgrade-all');
        var progress = document.getElementById('check-progress');
        var lastCheck = document.getElementById('last-check');
        var selectAll = document.getElementById('select-all');
        var bulkbar = document.getElementById('bulkbar');
        var emptyFilter = document.getElementById('empty-filter');

        var state = {mode: card.getAttribute('data-initial-filter') || 'all', text: '', sort: 'name', dir: 'asc'};

        function rows() {
            return Array.prototype.slice.call(tbody.querySelectorAll('tr[data-name]'));
        }

        function isUpdatable(row) {
            return row.getAttribute('data-updatable') === 'true';
        }

        function visibleRows() {
            return rows().filter(function (row) {
                return !row.hidden;
            });
        }

        /* -------------------------------------------------------------- */
        /* Rendering                                                       */
        /* -------------------------------------------------------------- */

        function setStatus(row, kind) {
            var cell = row.querySelector('[data-role="status"]');
            cell.textContent = '';
            if (kind === 'updatable') {
                cell.appendChild(PWA.el('span', {className: 'badge badge-warning', text: '更新可能'}));
            } else if (kind === 'latest') {
                cell.appendChild(PWA.el('span', {className: 'badge badge-success'}, [PWA.icon('check'), '最新']));
            } else if (kind === 'loading') {
                cell.appendChild(PWA.el('span', {className: 'skeleton'}));
            } else if (kind === 'error') {
                cell.appendChild(PWA.el('span', {className: 'badge', text: '取得失敗', title: '最新バージョンを取得できませんでした'}));
            } else {
                cell.appendChild(PWA.el('span', {className: 'badge', text: '未確認'}));
            }
        }

        function setLatest(row, latest, updatable) {
            row.setAttribute('data-latest', latest || '');
            row.setAttribute('data-updatable', updatable ? 'true' : 'false');
            var cell = row.querySelector('[data-role="latest"]');
            cell.textContent = latest || '—';
            setStatus(row, latest ? (updatable ? 'updatable' : 'latest') : 'unknown');
            row.querySelector('.row-actions > [data-action="upgrade"]').hidden = !updatable;
            // Offer "update" in the menu unless the package is known to be up to date.
            row.querySelector('[data-menu-upgrade]').hidden = Boolean(latest) && !updatable;
        }

        function updateCounts() {
            var all = rows().filter(function (row) {
                return !row.classList.contains('is-removed');
            });
            var updatable = all.filter(isUpdatable).length;
            document.getElementById('stat-total').textContent = all.length;
            document.getElementById('stat-updatable').textContent = updatable;
            card.querySelector('[data-count="all"]').textContent = all.length;
            card.querySelector('[data-count="updatable"]').textContent = updatable;
            upgradeAllButton.hidden = updatable === 0;
        }

        function applyFilter() {
            var term = state.text.toLowerCase();
            var shown = 0;
            rows().forEach(function (row) {
                var match = row.getAttribute('data-name').toLowerCase().indexOf(term) !== -1 &&
                    (state.mode === 'all' || isUpdatable(row));
                row.hidden = !match;
                if (match) {
                    shown++;
                } else {
                    setSelected(row, false);
                }
            });
            card.querySelectorAll('[data-filter]').forEach(function (button) {
                button.setAttribute('aria-pressed', String(button.getAttribute('data-filter') === state.mode));
            });
            var shortcut = document.querySelector('[data-filter-shortcut]');
            if (shortcut) {
                shortcut.setAttribute('aria-pressed', String(state.mode === 'updatable'));
            }
            if (emptyFilter) {
                emptyFilter.hidden = shown > 0 || rows().length === 0;
                document.getElementById('empty-filter-text').textContent = state.mode === 'updatable' && !term
                    ? '更新可能なパッケージはありません。「更新を確認」で最新の情報を取得できます。'
                    : '検索条件を変更してください。';
            }
            updateSelection();
        }

        function statusRank(row) {
            if (isUpdatable(row)) {
                return 0;
            }
            return row.getAttribute('data-latest') ? 2 : 1;
        }

        function applySort() {
            var factor = state.dir === 'asc' ? 1 : -1;
            var sorted = rows().sort(function (a, b) {
                var an = a.getAttribute('data-name').toLowerCase();
                var bn = b.getAttribute('data-name').toLowerCase();
                if (state.sort === 'status') {
                    var diff = statusRank(a) - statusRank(b);
                    if (diff) {
                        return diff * factor;
                    }
                }
                return an < bn ? -factor : an > bn ? factor : 0;
            });
            sorted.forEach(function (row) {
                tbody.appendChild(row);
            });
            card.querySelectorAll('.sort-btn').forEach(function (button) {
                if (button.getAttribute('data-sort') === state.sort) {
                    button.setAttribute('data-dir', state.dir);
                    button.querySelector('.arrow').textContent = state.dir === 'asc' ? '▲' : '▼';
                } else {
                    button.removeAttribute('data-dir');
                }
            });
        }

        /* -------------------------------------------------------------- */
        /* Selection                                                       */
        /* -------------------------------------------------------------- */

        function setSelected(row, selected) {
            var box = row.querySelector('.row-check');
            box.checked = selected;
            row.classList.toggle('is-selected', selected);
        }

        function selectedRows() {
            return rows().filter(function (row) {
                return row.querySelector('.row-check').checked && !row.hidden;
            });
        }

        function updateSelection() {
            var selected = selectedRows();
            var visible = visibleRows();
            bulkbar.hidden = selected.length === 0;
            document.getElementById('bulk-count').textContent = selected.length;
            selectAll.checked = visible.length > 0 && selected.length === visible.length;
            selectAll.indeterminate = selected.length > 0 && selected.length < visible.length;
        }

        /* -------------------------------------------------------------- */
        /* Version lookup                                                  */
        /* -------------------------------------------------------------- */

        function lookup(row, refresh) {
            var name = row.getAttribute('data-name');
            var installed = row.getAttribute('data-version');
            setStatus(row, 'loading');
            return PWA.getJSON('/api/package_versions?package_name=' + encodeURIComponent(name) +
                '&installed=' + encodeURIComponent(installed) + (refresh ? '&refresh=1' : ''))
                .then(function (data) {
                    setLatest(row, data.latest_version, data.update_available);
                    return true;
                }, function () {
                    setStatus(row, 'error');
                    return false;
                });
        }

        /** Run worker(item) for every item with limited concurrency. */
        function queue(items, worker, concurrency, onProgress) {
            var index = 0;
            var done = 0;
            var failed = 0;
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
                            onProgress(done, items.length);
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

        function checkUpdates() {
            var all = rows().filter(function (row) {
                return !row.classList.contains('is-removed');
            });
            if (!all.length) {
                return;
            }
            checkButton.disabled = true;
            progress.hidden = false;
            progress.classList.remove('indeterminate');
            var bar = progress.firstElementChild;
            bar.style.width = '0%';
            var label = checkButton.lastChild;
            var original = label.textContent;
            queue(all, function (row) {
                return lookup(row, true);
            }, 3, function (done, total) {
                bar.style.width = Math.round(done / total * 100) + '%';
                label.textContent = '確認中 ' + done + '/' + total;
            }).then(function (result) {
                label.textContent = original;
                checkButton.disabled = false;
                progress.hidden = true;
                lastCheck.textContent = '最終確認: たった今';
                updateCounts();
                applyFilter();
                var updatable = rows().filter(isUpdatable).length;
                PWA.toast({
                    status: result.failed ? 'error' : 'success',
                    title: '更新の確認が完了しました',
                    text: (updatable ? updatable + ' 個のパッケージを更新できます。' : 'すべてのパッケージが最新です。') +
                        (result.failed ? '（' + result.failed + ' 個は取得できませんでした）' : '')
                });
            });
        }

        /* -------------------------------------------------------------- */
        /* Operations                                                      */
        /* -------------------------------------------------------------- */

        function setRowBusy(row, busy) {
            row.classList.toggle('is-busy', busy);
            row.querySelectorAll('button, summary').forEach(function (el) {
                if (el.tagName === 'SUMMARY') {
                    el.setAttribute('aria-disabled', String(busy));
                } else if (!el.hasAttribute('data-perm-disabled')) {
                    el.disabled = busy;
                }
            });
        }

        function upgradeRow(row, opts) {
            var name = row.getAttribute('data-name');
            setRowBusy(row, true);
            setStatus(row, 'loading');
            return PWA.runOperation('upgrade', name, opts).then(function (data) {
                setRowBusy(row, false);
                if (data.ok) {
                    if (data.version) {
                        row.setAttribute('data-version', data.version);
                        row.querySelector('[data-role="version"]').textContent = data.version;
                    }
                    var latest = row.getAttribute('data-latest');
                    setLatest(row, latest || data.version, false);
                } else {
                    setStatus(row, isUpdatable(row) ? 'updatable' : (row.getAttribute('data-latest') ? 'latest' : 'unknown'));
                }
                updateCounts();
                return data.ok;
            });
        }

        function uninstallRow(row, opts) {
            var name = row.getAttribute('data-name');
            setRowBusy(row, true);
            return PWA.runOperation('uninstall', name, opts).then(function (data) {
                if (data.ok) {
                    row.classList.add('is-removed');
                    setSelected(row, false);
                    setTimeout(function () {
                        row.remove();
                        updateCounts();
                        applyFilter();
                    }, 1200);
                } else {
                    setRowBusy(row, false);
                }
                updateCounts();
                return data.ok;
            });
        }

        /** Sequentially run an operation for several rows with one summary toast. */
        function runBulk(targetRows, worker, label) {
            var total = targetRows.length;
            var toast = PWA.toast({status: 'running', title: total + ' 個のパッケージを' + label + 'しています', text: '0/' + total});
            var succeeded = 0;
            var failed = [];
            var chain = Promise.resolve();
            targetRows.forEach(function (row, i) {
                chain = chain.then(function () {
                    toast.update({status: 'running', title: total + ' 個のパッケージを' + label + 'しています',
                        text: (i + 1) + '/' + total + ' ' + row.getAttribute('data-name')});
                    return worker(row, {silent: true}).then(function (ok) {
                        if (ok) {
                            succeeded++;
                        } else {
                            failed.push(row.getAttribute('data-name'));
                        }
                    });
                });
            });
            return chain.then(function () {
                toast.update({
                    status: failed.length ? 'error' : 'success',
                    title: succeeded + ' 個のパッケージを' + label + 'しました',
                    text: failed.length ? '失敗: ' + failed.join(', ') + '（各パッケージの詳細画面から再実行できます）' : ''
                });
            });
        }

        function confirmUpgrade(targetRows) {
            var names = targetRows.map(function (row) {
                var latest = row.getAttribute('data-latest');
                return row.getAttribute('data-name') + (latest && isUpdatable(row) ? ' → ' + latest : '');
            });
            return PWA.confirm({
                icon: 'upgrade',
                title: targetRows.length === 1 ? targetRows[0].getAttribute('data-name') + ' を更新しますか？'
                    : targetRows.length + ' 個のパッケージを更新しますか？',
                message: targetRows.length === 1
                    ? '最新バージョンに更新します（pip install --upgrade）。'
                    : '各パッケージを最新バージョンに更新します（pip install --upgrade）。',
                list: names,
                note: '依存関係のあるパッケージも同時に更新されることがあります。',
                confirmText: '更新する'
            });
        }

        /* -------------------------------------------------------------- */
        /* Events                                                          */
        /* -------------------------------------------------------------- */

        tbody.addEventListener('click', function (event) {
            var button = event.target.closest('[data-action]');
            if (!button || button.disabled) {
                return;
            }
            var row = button.closest('tr[data-name]');
            var action = button.getAttribute('data-action');
            if (action === 'upgrade') {
                confirmUpgrade([row]).then(function (ok) {
                    if (ok) {
                        upgradeRow(row);
                    }
                });
            } else if (action === 'uninstall') {
                PWA.confirmUninstall([row.getAttribute('data-name')]).then(function (ok) {
                    if (ok) {
                        uninstallRow(row);
                    }
                });
            }
        });

        tbody.addEventListener('change', function (event) {
            if (event.target.classList.contains('row-check')) {
                var row = event.target.closest('tr');
                row.classList.toggle('is-selected', event.target.checked);
                updateSelection();
            }
        });

        selectAll.addEventListener('change', function () {
            visibleRows().forEach(function (row) {
                setSelected(row, selectAll.checked);
            });
            updateSelection();
        });

        bulkbar.addEventListener('click', function (event) {
            var button = event.target.closest('[data-bulk]');
            if (!button) {
                return;
            }
            var action = button.getAttribute('data-bulk');
            var selected = selectedRows();
            if (action === 'clear') {
                rows().forEach(function (row) {
                    setSelected(row, false);
                });
                updateSelection();
            } else if (action === 'upgrade') {
                confirmUpgrade(selected).then(function (ok) {
                    if (ok) {
                        runBulk(selected, upgradeRow, '更新');
                    }
                });
            } else if (action === 'uninstall') {
                var removable = selected.filter(function (row) {
                    return row.getAttribute('data-protected') !== 'true';
                });
                var skipped = selected.length - removable.length;
                if (!removable.length) {
                    PWA.toast({status: 'error', title: '選択したパッケージは削除できません',
                        text: 'PipWebAdmin の動作に必要なパッケージです。'});
                    return;
                }
                PWA.confirmUninstall(removable.map(function (row) {
                    return row.getAttribute('data-name');
                })).then(function (ok) {
                    if (ok) {
                        if (skipped) {
                            PWA.toast({status: 'info', title: skipped + ' 個の保護されたパッケージはスキップします'});
                        }
                        runBulk(removable, uninstallRow, '削除');
                    }
                });
            }
        });

        upgradeAllButton.addEventListener('click', function () {
            var targets = rows().filter(function (row) {
                return isUpdatable(row) && !row.classList.contains('is-removed');
            });
            if (!targets.length) {
                return;
            }
            confirmUpgrade(targets).then(function (ok) {
                if (ok) {
                    runBulk(targets, upgradeRow, '更新');
                }
            });
        });

        checkButton.addEventListener('click', checkUpdates);

        filterInput.addEventListener('input', function () {
            state.text = filterInput.value.trim();
            applyFilter();
        });

        card.querySelectorAll('[data-filter]').forEach(function (button) {
            button.addEventListener('click', function () {
                state.mode = button.getAttribute('data-filter');
                applyFilter();
            });
        });

        var shortcut = document.querySelector('[data-filter-shortcut]');
        if (shortcut) {
            shortcut.addEventListener('click', function () {
                state.mode = state.mode === 'updatable' ? 'all' : 'updatable';
                applyFilter();
            });
        }

        card.querySelectorAll('.sort-btn').forEach(function (button) {
            button.addEventListener('click', function () {
                var key = button.getAttribute('data-sort');
                state.dir = state.sort === key && state.dir === 'asc' ? 'desc' : 'asc';
                state.sort = key;
                applySort();
            });
        });

        // Mark permanently disabled buttons so busy-state toggling keeps them disabled.
        tbody.querySelectorAll('button:disabled').forEach(function (button) {
            button.setAttribute('data-perm-disabled', '');
        });

        applyFilter();

        // Fill in unknown latest versions in the background (uses the server cache).
        var unknown = rows().filter(function (row) {
            return !row.getAttribute('data-latest');
        });
        queue(unknown, function (row) {
            return lookup(row, false);
        }, 2).then(function () {
            if (unknown.length) {
                updateCounts();
                applyFilter();
            }
        });
    });
})();
