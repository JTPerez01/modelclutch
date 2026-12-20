const inputs = [...document.querySelectorAll(".inputs input")];
const total = document.querySelector("output");
const breakdown = document.querySelector("#breakdown");
const rows = document.querySelectorAll("tbody tr");

function gib(value) {
  return value > 0 && value < 0.01 ? "<0.01 GiB" : `${value.toFixed(2)} GiB`;
}

function estimate() {
  const valid = inputs.every(input => input.validity.valid);
  const fields = Object.fromEntries(inputs.map(input => [input.id, input.valueAsNumber]));
  const { weights, tokens, layers, heads, key, value } = fields;
  const perToken = 2 * layers * heads * (key + value) / 2 ** 30;
  total.textContent = valid ? gib(weights + tokens * perToken) : "—";
  breakdown.textContent = valid
    ? `${gib(weights)} files + ${gib(tokens * perToken)} cache`
    : "Check the highlighted values. Counts must be positive whole numbers.";
  for (const row of rows) {
    const context = Number(row.cells[0].textContent.replaceAll(",", ""));
    row.cells[1].textContent = valid ? gib(context * perToken) : "—";
    row.cells[2].textContent = valid ? gib(weights + context * perToken) : "—";
  }
}

document.querySelector(".inputs").addEventListener("input", estimate);
estimate();
