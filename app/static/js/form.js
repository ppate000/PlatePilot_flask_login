// ── Row removal ─────────────────────────────────────────────
function removeRow(button) {
  const row = button.closest('.ingredient-row, .step-row');
  const wrapper = row.parentElement;
  if (wrapper.children.length > 1) {
    row.style.opacity = '0';
    row.style.transform = 'scale(0.97)';
    row.style.transition = 'opacity 0.18s ease, transform 0.18s ease';
    setTimeout(() => row.remove(), 180);
  }
}

// ── Add ingredient row ───────────────────────────────────────
function addIngredientRow() {
  const wrapper = document.getElementById('ingredients-wrapper');
  if (!wrapper) return;

  const row = document.createElement('div');
  row.className = 'inline-row ingredient-row';
  row.style.opacity = '0';
  row.style.transform = 'translateY(6px)';
  row.innerHTML = `
    <input type="text" name="ingredient_name" placeholder="e.g. Olive oil" required>
    <input type="text" name="ingredient_amount" placeholder="e.g. 2 tbsp">
    <button type="button" class="danger-button" onclick="removeRow(this)" title="Remove">✕</button>
  `;
  wrapper.appendChild(row);

  // Animate in
  requestAnimationFrame(() => {
    row.style.transition = 'opacity 0.2s ease, transform 0.2s ease';
    row.style.opacity = '1';
    row.style.transform = 'translateY(0)';
  });

  // Focus first input
  row.querySelector('input').focus();
}

// ── Add step row ─────────────────────────────────────────────
function addStepRow() {
  const wrapper = document.getElementById('steps-wrapper');
  if (!wrapper) return;

  const stepCount = wrapper.children.length + 1;
  const row = document.createElement('div');
  row.className = 'step-row';
  row.style.opacity = '0';
  row.style.transform = 'translateY(6px)';
  row.innerHTML = `
    <textarea name="step_text" rows="2" placeholder="Step ${stepCount}: Describe this step…" required></textarea>
    <button type="button" class="danger-button" onclick="removeRow(this)" title="Remove">✕</button>
  `;
  wrapper.appendChild(row);

  requestAnimationFrame(() => {
    row.style.transition = 'opacity 0.2s ease, transform 0.2s ease';
    row.style.opacity = '1';
    row.style.transform = 'translateY(0)';
  });

  row.querySelector('textarea').focus();
}

// ── Auto-dismiss flash messages ──────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  const flashes = document.querySelectorAll('.flash');
  flashes.forEach(flash => {
    setTimeout(() => {
      flash.style.transition = 'opacity 0.5s ease, transform 0.5s ease, max-height 0.5s ease';
      flash.style.opacity = '0';
      flash.style.transform = 'translateY(-6px)';
      setTimeout(() => flash.remove(), 500);
    }, 4500);
  });
});
