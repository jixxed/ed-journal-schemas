/*
 * Zensical always renders the search filter panel, even when no pages use
 * tags. Hide it while the tag list is empty, and show it again if tags are
 * added later. The search dialog lives in a shadow root, so this cannot be
 * done with the site stylesheet.
 */
(() => {
  const enhance = (root) => {
    if (root.__tagFiltersEnhanced) {
      return;
    }

    root.__tagFiltersEnhanced = true;

    const update = () => {
      const button = root.querySelector('button[aria-label="Filters"]');
      const sidebar = root.querySelector('[id$="-filters"]');

      if (!button || !sidebar) {
        return;
      }

      const list = sidebar.querySelector("ol");
      const empty = !list || list.children.length === 0;

      button.style.display = empty ? "none" : "";
      sidebar.style.display = empty ? "none" : "";
    };

    update();

    new MutationObserver(update).observe(root, {
      childList: true,
      subtree: true,
    });
  };

  const scan = () => {
    for (const host of document.body.children) {
      if (host.shadowRoot) {
        enhance(host.shadowRoot);
      }
    }
  };

  scan();

  new MutationObserver(scan).observe(document.body, { childList: true });
})();
