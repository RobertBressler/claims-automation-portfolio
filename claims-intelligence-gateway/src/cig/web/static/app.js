// Click a field row to highlight its supporting evidence in the source document.
document.querySelectorAll("[data-key]").forEach((row) => {
  row.addEventListener("click", () => {
    const key = row.dataset.key;
    document.querySelectorAll("mark.active, [data-key].active").forEach((m) => m.classList.remove("active"));
    row.classList.add("active");
    const marks = [...document.querySelectorAll("mark[data-keys]")].filter((m) => m.dataset.keys.split(" ").includes(key));
    marks.forEach((m) => m.classList.add("active"));
    if (marks.length) marks[0].scrollIntoView({ block: "center", behavior: "smooth" });
  });
});
