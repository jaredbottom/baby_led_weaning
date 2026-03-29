// BLW Tracker — client-side helpers

// Highlight the current date input if it's not today
document.addEventListener('DOMContentLoaded', function () {
  const dateInputs = document.querySelectorAll('input[type="date"]');
  const todayStr   = new Date().toISOString().slice(0, 10);
  dateInputs.forEach(inp => {
    if (inp.name === 'date' && inp.value && inp.value !== todayStr) {
      inp.classList.add('border-warning');
    }
  });
});
