/* Panel "Einordnung" in the block editor. Values are metadata and part of each version. */
(function (wp, docs) {
    if (!wp || !docs) return;
    var el = wp.element.createElement;
    var c = wp.components;

    /* A page that does not exist yet stays selected, so saving does not lose it. */
    function successors(current, id) {
        var options = [{ value: '', label: 'Keine' }].concat(docs.pages.filter(function (page) { return page.id !== id; }));
        var known = options.some(function (option) { return option.value === (current || ''); });
        return known ? options : options.concat({ value: current, label: current + ' (fehlt noch)' });
    }

    function Panel() {
        var post = wp.data.useSelect(function (select) {
            var editor = select('core/editor');
            return { type: editor.getCurrentPostType(), id: editor.getCurrentPostId(), isNew: editor.isEditedPostNew() };
        }, []);
        var state = wp.coreData.useEntityProp('postType', docs.type, 'meta');
        if (post.type !== docs.type) return null;
        var meta = state[0] || {};
        var set = function (key, value) {
            var change = {};
            change['_bioco_doc_' + key] = value;
            state[1](Object.assign({}, meta, change));
        };
        var archived = meta._bioco_doc_archived || '';
        return el(wp.editor.PluginDocumentSettingPanel, { name: 'bioco-docs', title: 'Einordnung' },
            el(c.TextControl, {
                label: 'Bereich', help: 'Zum Beispiel Redaktion oder Administration.', list: 'bioco-docs-sections',
                value: meta._bioco_doc_section || '', onChange: function (value) { set('section', value); },
                __next40pxDefaultSize: true, __nextHasNoMarginBottom: true
            }),
            el('datalist', { id: 'bioco-docs-sections' }, docs.sections.map(function (name) {
                return el('option', { key: name, value: name });
            })),
            el(c.TextControl, {
                label: 'Reihenfolge', help: 'Kleinere Zahlen stehen weiter oben.', type: 'number',
                value: String(meta._bioco_doc_order || 0),
                onChange: function (value) { set('order', parseInt(value, 10) || 0); },
                __next40pxDefaultSize: true, __nextHasNoMarginBottom: true
            }),
            el(c.ToggleControl, {
                label: 'Im Archiv', help: archived ? 'Archiviert seit ' + archived.split('-').reverse().join('.') + '.' : 'Für veraltete Seiten.',
                checked: archived !== '', onChange: function (on) { set('archived', on ? docs.today : ''); },
                __nextHasNoMarginBottom: true
            }),
            archived !== '' && el(c.SelectControl, {
                label: 'Nachfolgeseite', help: 'Der Hinweis auf der archivierten Seite führt dorthin.',
                value: meta._bioco_doc_successor || '', onChange: function (value) { set('successor', value); },
                options: successors(meta._bioco_doc_successor, post.id),
                __next40pxDefaultSize: true, __nextHasNoMarginBottom: true
            }),
            !post.isNew && el(c.ExternalLink, { href: docs.readUrl + post.id }, 'Seite lesen')
        );
    }
    wp.plugins.registerPlugin('bioco-docs', { render: Panel });
})(window.wp, window.biocoDocs);
