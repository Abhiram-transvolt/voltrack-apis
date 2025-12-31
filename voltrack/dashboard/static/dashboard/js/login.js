
        // Initialize Lucide icons
        lucide.createIcons();

        const pwd = document.getElementById("password");
        const toggle = document.getElementById("togglePassword");
        const eyeOpen = document.getElementById("eyeOpen");
        const eyeClosed = document.getElementById("eyeClosed");
        const loginForm = document.querySelector("form");
        const loginButton = document.getElementById("loginButton");
        const loadingSpinner = document.getElementById("loadingSpinner");
        const loginIcon = document.getElementById("loginIcon");
        const buttonText = document.getElementById("buttonText");

        // Collapsible form toggle
        const toggleLoginFormBtn = document.getElementById("toggleLoginForm");
        const loginFormContainer = document.getElementById("loginFormContainer");
        const chevronIcon = document.getElementById("chevronIcon");

        if (toggleLoginFormBtn && loginFormContainer) {
          toggleLoginFormBtn.addEventListener("click", function () {
            const isHidden = loginFormContainer.classList.contains("hidden");
            
            if (isHidden) {
              loginFormContainer.classList.remove("hidden");
              chevronIcon.style.transform = "rotate(180deg)";
            } else {
              loginFormContainer.classList.add("hidden");
              chevronIcon.style.transform = "rotate(0deg)";
            }
            
            // Reinitialize Lucide icons for the newly shown form
            lucide.createIcons();
          });
        }

        // Password visibility toggle
        if (toggle && pwd) {
          toggle.addEventListener("click", function () {
            const isPassword = pwd.getAttribute("type") === "password";
            pwd.setAttribute("type", isPassword ? "text" : "password");
            eyeOpen.classList.toggle("hidden", !isPassword);
            eyeClosed.classList.toggle("hidden", isPassword);
            // keep focus on the input after toggle
            pwd.focus();
          });
        }

        // Form submission loading state
        if (loginForm && loginButton) {
          loginForm.addEventListener("submit", function (e) {
            // Show loading state
            loginButton.disabled = true;
            loginButton.classList.add("opacity-75", "cursor-not-allowed");
            loginButton.classList.remove("hover:bg-blue-700");

            // Show spinner and hide login icon
            loadingSpinner.classList.remove("hidden");
            loginIcon.classList.add("hidden");
            buttonText.textContent = "Signing in...";

            // Optional: Add a minimum loading time to show the spinner
            setTimeout(function () {
              if (!loginForm.checkValidity()) {
                resetLoginButton();
              }
            }, 100);
          });
        }

        // Reset login button function
        function resetLoginButton() {
          if (loginButton) {
            loginButton.disabled = false;
            loginButton.classList.remove("opacity-75", "cursor-not-allowed");
            loginButton.classList.add("hover:bg-blue-700");
            loadingSpinner.classList.add("hidden");
            loginIcon.classList.remove("hidden");
            buttonText.textContent = "Login";
          }
        }

        // Reset button state if there are validation errors
        window.addEventListener("load", function () {
          resetLoginButton();
        });

        // Handle browser back button
        window.addEventListener("pageshow", function () {
          resetLoginButton();
        });