const menuButton = document.querySelector(".menubutton");
const sidebar = document.querySelector(".sidebar");

function toggleMenu(open) {
  sidebar.classList.toggle("open", open);
  menuButton.setAttribute("aria-expanded", String(open));
}

menuButton.addEventListener("click", () => toggleMenu(!sidebar.classList.contains("open")));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && sidebar.classList.contains("open")) {
    toggleMenu(false);
    menuButton.focus();
  }
});

const quiz = document.querySelector("#quiz");
if (quiz) {
  const progress = document.querySelector("#quiz-progress");
  const updateProgress = () => {
    const answered = quiz.querySelectorAll("input:checked").length;
    progress.textContent = `Đã trả lời ${answered} / 30 câu`;
  };
  quiz.addEventListener("change", updateProgress);
  updateProgress();
}
