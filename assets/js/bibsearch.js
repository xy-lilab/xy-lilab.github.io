const input = document.getElementById("bibsearch");
const container = input?.closest(".v2-section")?.querySelector(".publications");

if (container) {
  const category = document.getElementById("bibfilter-category");
  const subtype = document.getElementById("bibfilter-subcategory");
  const type = document.getElementById("bibfilter-type");
  const nature = document.getElementById("bibfilter-nature");
  const status = document.getElementById("bibfilter-status");
  const normalize = text => text.toLowerCase().replace(/\s+/g, " ").trim();

  // Index only the adjacent list, excluding the featured section, hidden
  // citation counts and translated action labels.
  const groups = Array.from(container.querySelectorAll("ol.bibliography"), list => {
    const heading = list.previousElementSibling;
    const items = Array.from(list.querySelectorAll(":scope > li.bib-entry"), node => {
      const row = node.querySelector(".bib-row");
      const text = Array.from(row.querySelectorAll(".bib-title a, .bib-authors, .bib-meta"),
        el => el.textContent).join(" ");
      return { node, data: row.dataset, text: normalize(text) };
    });
    return { list, items, heading: heading?.matches("h2.bibliography") ? heading : null };
  });
  const records = groups.flatMap(group => group.items.map(item => item.data));
  const subtypes = Array.from(subtype.options);

  // Reuse the original native options. Some native pickers ignore option.hidden.
  function updateSubtypes() {
    const selected = subtype.value;
    const allowed = new Set(records.filter(row => !category.value || row.category === category.value)
      .map(row => row.subcategory));
    subtype.replaceChildren(...subtypes.filter(option => !option.value || allowed.has(option.value)));
    subtype.value = allowed.has(selected) ? selected : "";
  }

  function render() {
    const query = normalize(input.value);
    let visible = 0;
    for (const { list, items, heading } of groups) {
      const before = visible;
      for (const { node, data, text } of items) {
        node.hidden = !(text.includes(query)
          && (!category.value || data.category === category.value)
          && (!subtype.value || data.subcategory === subtype.value)
          && (!type.value || data.type === type.value)
          && (!nature.value || data[nature.value] === "true"));
        if (!node.hidden) visible++;
      }
      list.hidden = visible === before;
      if (heading) heading.hidden = list.hidden;
    }
    const filtered = query || category.value || subtype.value || type.value || nature.value;
    status.textContent = filtered
      ? status.dataset.template.replace("{visible}", visible).replace("{total}", records.length)
      : "";
  }

  for (const option of Array.from(type.options)) {
    if (option.value && !records.some(row => row.type === option.value)) option.remove();
  }
  // History navigation may reload the document instead of restoring it from cache.
  const fields = [input, category, subtype, type, nature];
  container.addEventListener("click", event => {
    if (event.target.closest(".bib-title a, .bib-link")) {
      const filters = Object.fromEntries(fields.map(field => [field.id, field.value]));
      history.replaceState({ ...history.state, bibFilters: filters }, "");
    }
  });

  input.addEventListener("input", render);
  category.addEventListener("change", updateSubtypes);
  for (const field of [category, subtype, type, nature]) field.addEventListener("change", render);
  window.addEventListener("pageshow", () => {
    const saved = history.state?.bibFilters;
    if (saved) {
      for (const field of fields) field.value = saved[field.id] ?? "";
    }
    updateSubtypes();
    render();
  });
  updateSubtypes();
  render();
}
