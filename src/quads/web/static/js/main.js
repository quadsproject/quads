// Get the button:
let mybutton = document.getElementById("myBtn");

// When the user scrolls down 20px from the top of the document, show the button
window.onscroll = function() {scrollFunction()};

function scrollFunction() {
  if (document.body.scrollTop > 20 || document.documentElement.scrollTop > 20) {
    mybutton.style.display = "block";
  } else {
    mybutton.style.display = "none";
  }
}

// When the user clicks on the button, scroll to the top of the document
function topFunction() {
  // scroll-behavior:auto keeps fragment navigation instant; the button
  // keeps its smooth glide, except for reduced-motion users.
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (!reduceMotion && 'scrollBehavior' in document.documentElement.style) {
    window.scrollTo({top: 0, behavior: 'smooth'});
  } else {
    document.body.scrollTop = 0; // For Safari
    document.documentElement.scrollTop = 0;
  }
}

// Theme Toggler Logic
document.addEventListener('DOMContentLoaded', (event) => {
    const themeToggleBtn = document.getElementById('themeToggleBtn');
    const htmlElement = document.documentElement;

    // Apply the saved theme on initial load
    let currentTheme = localStorage.getItem('theme') ? localStorage.getItem('theme') : 'light'; // Default to light
    htmlElement.setAttribute('data-bs-theme', currentTheme);

    // Add event listener for the theme toggle button
    themeToggleBtn.addEventListener('click', function() { // Listen on the button
        let theme = htmlElement.getAttribute('data-bs-theme');

        // Toggle theme
        if (theme === 'dark') {
            htmlElement.setAttribute('data-bs-theme', 'light');
            localStorage.setItem('theme', 'light');
        } else {
            htmlElement.setAttribute('data-bs-theme', 'dark');
            localStorage.setItem('theme', 'dark');
        }
    });
});

// URL#hash targets must stay framed while lazy loading shifts the page.
// Armed on load/hashchange, disarmed by user interaction; page scripts
// call settle() after each async section fills.
const anchorSettler = {
    armed: false,
    arm() {
        if (window.location.hash) {
            this.armed = true;
        }
    },
    settle() {
        if (!this.armed || !window.location.hash) {
            return;
        }
        let id = window.location.hash.slice(1);
        try {
            id = decodeURIComponent(id);
        } catch (e) {
            // keep the raw fragment when it is not valid percent-encoding
        }
        document.getElementById(id)?.scrollIntoView();
    },
};
window.anchorSettler = anchorSettler;
window.addEventListener('DOMContentLoaded', () => anchorSettler.arm());
window.addEventListener('hashchange', () => {
    anchorSettler.arm();
    anchorSettler.settle();
});
['wheel', 'touchmove', 'mousedown'].forEach((event) => {
    window.addEventListener(event, () => {
        anchorSettler.armed = false;
    }, {passive: true});
});
window.addEventListener('keydown', (event) => {
    if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) {
        anchorSettler.armed = false;
    }
}, {passive: true});
