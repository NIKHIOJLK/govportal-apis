// SYNTHETIC fixture shaped like ecourtindia_v6/js/components.js
function showLoader() { $("#loading").show(); }

function ajaxCall(jsonobj)
{
    var delimeter="b64ttds7eew4";
    var settings = {
        url: jsonobj.url,
        type: "POST",
        dataType: "json",
        data: jsonobj.data + "&ajax_req=true&app_token=" + $("#app_token").val(),
        headers: {
            "delimeter": delimeter,
            "Xgy786trbsd7y": delimeter
        },
        beforeSend: showLoader
    };
    return $.ajax(settings);
}

function downloadOrder(url) {
    $.ajax({ url: url, headers: { "Accept": "application/pdf" } });
}
