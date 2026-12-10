// Starts the page: everything above is loaded, so the first paint and the poll may begin. The core's file.
// Each batch's own start-up goes in its own file as a top-level statement (they run in file order, before this one);
// nothing here changes except to start a new part that needs the whole page to exist first.
applyTheme();
setMode("idle");
// The microphone never opens by itself on load (a page acts only on a press): with Live kept on, one press of the microphone starts it.
restoreDraft();
// The field takes the focus on load on a laptop or desktop, touch screen or not, so a keyboard user starts in it; a phone does not,
// since that would open its keyboard over the page.
if (matchMedia("(hover: hover) and (pointer: fine)").matches || matchMedia("(min-width: 701px)").matches) $("text").focus();
startPage();   // call-dictate.js: the poll for a call, nothing for the page with no call, the note read once for a past note
