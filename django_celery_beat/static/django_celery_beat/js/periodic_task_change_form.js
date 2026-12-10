'use strict';
django.jQuery(function($) {
    const readableCrontabsScript = document.getElementById('readable-crontabs');
    if (!readableCrontabsScript) {
        return;
    }
    const readableCrontabs = JSON.parse(readableCrontabsScript.textContent);

    let crontabHelp = $('.field-crontab .help > div');
    if (!crontabHelp.length) {
        crontabHelp = $('.field-crontab .help');
    }
    const originalCrontabHelp = crontabHelp.html();

    const updateCrontabHelp = function(additional) {
        crontabHelp.html(originalCrontabHelp).append(
            '<br>', document.createTextNode(`Translation: ${additional}`));
    };

    $('.field-crontab_translation').hide();
    $('.field-crontab').on('change', function() {
        updateCrontabHelp(readableCrontabs[$('#id_crontab').val()]);
    });
});
