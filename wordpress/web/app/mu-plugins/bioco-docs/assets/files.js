/* Pictures and files in the block editor go to the protected storage of the documentation. */
(function (wp) {
    if (!wp || !wp.apiFetch || !wp.hooks) return;
    var library = /^\/?wp\/v2\/media(?=$|[/?])/;
    var last = Promise.resolve();
    // Runs before the answers that WordPress has preloaded for the media library.
    wp.apiFetch.use(function (options, next) {
        if (typeof options.path !== 'string' || !library.test(options.path)) return next(options);
        var send = function () {
            return next(Object.assign({}, options, { path: options.path.replace(library, '/bioco-docs/v1/files') }));
        };
        if (options.method !== 'POST') return send();
        // The server takes one file at a time, a gallery sends all at once.
        var answer = last.then(send, send);
        last = answer;
        return answer;
    });
    // The button for the media library. Its files are public.
    wp.hooks.addFilter('editor.MediaUpload', 'bioco-docs/files', function () {
        return function () { return null; };
    }, 100);
})(window.wp);
