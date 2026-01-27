/**
 * PipWebAdmin JavaScript
 * 
 * This file contains JavaScript functions for the PipWebAdmin application.
 */

// Wait for the DOM to be fully loaded
document.addEventListener('DOMContentLoaded', function() {
    // Add loading state to forms on submit
    setupFormLoading();
    
    // Setup confirmation dialogs
    setupConfirmations();
});

/**
 * Add loading state to forms when submitted
 */
function setupFormLoading() {
    const forms = document.querySelectorAll('form');
    
    forms.forEach(form => {
        // Skip forms that have confirmation dialogs
        if (form.hasAttribute('onsubmit')) {
            return;
        }
        
        form.addEventListener('submit', function(e) {
            // Don't add loading state to forms that update the cache
            if (form.action.includes('/update_cache')) {
                return;
            }
            
            // Add loading class to the closest card or container
            const container = form.closest('.card') || form.closest('.container');
            if (container) {
                container.classList.add('loading');
            }
            
            // Disable submit buttons
            const buttons = form.querySelectorAll('button[type="submit"]');
            buttons.forEach(button => {
                button.disabled = true;
                
                // Store original text and add spinner
                button.dataset.originalText = button.innerHTML;
                button.innerHTML = '<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span> 処理中...';
            });
        });
    });
}

/**
 * Setup confirmation dialogs for dangerous actions
 */
function setupConfirmations() {
    // This is handled via the onsubmit attribute in the HTML
    // But we could add additional confirmation dialogs here if needed
}

/**
 * Show a loading overlay on the entire page
 * @param {string} message - The message to display
 */
function showPageLoading(message = '処理中...') {
    // Create loading overlay if it doesn't exist
    let overlay = document.getElementById('page-loading-overlay');
    
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'page-loading-overlay';
        overlay.style.position = 'fixed';
        overlay.style.top = '0';
        overlay.style.left = '0';
        overlay.style.width = '100%';
        overlay.style.height = '100%';
        overlay.style.backgroundColor = 'rgba(255, 255, 255, 0.7)';
        overlay.style.display = 'flex';
        overlay.style.justifyContent = 'center';
        overlay.style.alignItems = 'center';
        overlay.style.zIndex = '9999';
        
        const content = document.createElement('div');
        content.style.background = '#fff';
        content.style.padding = '20px';
        content.style.borderRadius = '5px';
        content.style.boxShadow = '0 0 10px rgba(0, 0, 0, 0.1)';
        content.style.textAlign = 'center';
        
        const spinner = document.createElement('div');
        spinner.className = 'spinner-border text-primary';
        spinner.setAttribute('role', 'status');
        
        const messageEl = document.createElement('div');
        messageEl.id = 'page-loading-message';
        messageEl.style.marginTop = '10px';
        messageEl.textContent = message;
        
        content.appendChild(spinner);
        content.appendChild(messageEl);
        overlay.appendChild(content);
        document.body.appendChild(overlay);
    } else {
        document.getElementById('page-loading-message').textContent = message;
        overlay.style.display = 'flex';
    }
}

/**
 * Hide the page loading overlay
 */
function hidePageLoading() {
    const overlay = document.getElementById('page-loading-overlay');
    if (overlay) {
        overlay.style.display = 'none';
    }
}

/**
 * Handle package installation form
 * - Add version selection when a package is selected
 */
function setupPackageInstallForm() {
    const packageInput = document.getElementById('package_name');
    if (!packageInput) return;
    
    // When a package is selected from autocomplete, fetch versions
    packageInput.addEventListener('autocompleteselect', function(e, ui) {
        const packageName = ui.item.value;
        
        // Show loading
        showPageLoading(`${packageName} のバージョン情報を取得中...`);
        
        // Fetch versions (this would be implemented server-side)
        // For now, we'll just hide the loading after a delay
        setTimeout(hidePageLoading, 1000);
    });
}