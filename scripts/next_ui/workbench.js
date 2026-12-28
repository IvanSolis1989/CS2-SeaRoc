const select = (selector, from = document) => [...from.querySelectorAll(selector)];
const one = (selector, from = document) => from.querySelector(selector);
const toggle = (button, active) => button.setAttribute("aria-pressed", String(active));

for (const selector of select("[data-choose-scene]")) {
  selector.addEventListener("click", () => {
    for (const tab of select("[data-choose-scene]")) toggle(tab, tab === selector);
    for (const panel of select("[data-scene]")) panel.hidden = panel.dataset.scene !== selector.dataset.chooseScene;
  });
}

for (const panel of select("[data-scene]")) {
  const choices = select("[data-choose-variant]", panel);
  const drawings = select("[data-variant]", panel);
  const compare = one("[data-compare]", panel);
  const controls = select("[data-zoom]", panel);
  const scales = [100, 135, 180, 240, 320];
  let activeVariant = choices[0].dataset.chooseVariant;
  let comparing = false;
  let scaleIndex = 0;
  panel.dataset.variantCount = String(drawings.length);

  function updateDrawings() {
    panel.classList.toggle("is-comparing", comparing);
    toggle(compare, comparing);
    for (const choice of choices) toggle(choice, !comparing && choice.dataset.chooseVariant === activeVariant);
    for (const drawing of drawings) drawing.hidden = !comparing && drawing.dataset.variant !== activeVariant;
  }

  function updateScale() {
    panel.style.setProperty("--figure-scale", scales[scaleIndex] + "%");
    controls[0].disabled = scaleIndex === 0;
    controls[1].textContent = scales[scaleIndex] + "%";
    controls[2].disabled = scaleIndex === scales.length - 1;
    if (scaleIndex === 0) {
      for (const canvas of select(".drawing-canvas", panel)) {
        canvas.scrollLeft = 0;
        canvas.scrollTop = 0;
      }
    }
  }

  for (const choice of choices) {
    choice.addEventListener("click", () => {
      activeVariant = choice.dataset.chooseVariant;
      comparing = false;
      updateDrawings();
    });
  }
  compare.addEventListener("click", () => {
    comparing = !comparing;
    updateDrawings();
  });
  for (const control of controls) {
    control.addEventListener("click", () => {
      const move = Number(control.dataset.zoom);
      scaleIndex = move === 0 ? 0 : Math.max(0, Math.min(scales.length - 1, scaleIndex + move));
      updateScale();
    });
  }
  updateScale();
}

const cards = select("[data-mod]");
if (cards.length > 0) {
  const filters = select("[data-mod-filter]");
  const search = one("[data-mod-search]");
  const count = one("[data-mod-count]");
  const reset = one("[data-mod-reset]");
  const searchable = cards.map(card => card.textContent.toLocaleLowerCase());

  function applyFilters() {
    const query = search.value.trim().toLocaleLowerCase();
    let shown = 0;
    cards.forEach((card, index) => {
      card.hidden = filters.some(filter => filter.value && card.dataset[filter.dataset.modFilter] !== filter.value)
        || !searchable[index].includes(query);
      if (!card.hidden) shown += 1;
    });
    count.textContent = shown + " / " + cards.length + " 项";
  }

  for (const filter of filters) filter.addEventListener("change", applyFilters);
  search.addEventListener("input", applyFilters);
  reset.addEventListener("click", () => {
    for (const filter of filters) filter.value = "";
    search.value = "";
    applyFilters();
    search.focus();
  });
}
