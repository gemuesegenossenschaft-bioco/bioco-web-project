/* Pictures and files in the block editor go to the protected storage of the documentation. */
(function (wp) {
    if (!wp || !wp.apiFetch || !wp.hooks) return;
    var library = /^\/?wp\/v2\/media(?=$|[/?])/;
    // Runs before the answers that WordPress has preloaded for the media library.
    wp.apiFetch.use(function (options, next) {
        if (typeof options.path !== 'string' || !library.test(options.path)) return next(options);
        return next(Object.assign({}, options, { path: options.path.replace(library, '/bioco-docs/v1/files') }));
    });
    // The button for the media library. Its files are public.
    wp.hooks.addFilter('editor.MediaUpload', 'bioco-docs/files', function () {
        return function () { return null; };
    }, 100);
})(window.wp);
