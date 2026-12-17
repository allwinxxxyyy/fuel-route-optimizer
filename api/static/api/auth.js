"use strict";

const landingView = document.getElementById("landingView");
const plannerView = document.getElementById("plannerView");
const loginForm = document.getElementById("loginForm");
const emailInput = document.getElementById("loginEmail");
const passwordInput = document.getElementById("loginPassword");
const authError = document.getElementById("authError");
const signedInEmail = document.getElementById("signedInEmail");

function showPlanner(email) {
    landingView.hidden = true;
    plannerView.hidden = false;
    signedInEmail.textContent = email;
    window.scrollTo(0, 0);

    requestAnimationFrame(() => {
        requestAnimationFrame(() => {
            window.dispatchEvent(new Event("fuel-route:planner-shown"));
        });
    });
}

function showLanding() {
    plannerView.hidden = true;
    landingView.hidden = false;
    window.scrollTo(0, 0);
    loginForm.reset();
    authError.hidden = true;
    authError.textContent = "";
    signedInEmail.textContent = "Prototype session";
    document.getElementById("loginEmail").focus();
}

loginForm.addEventListener("submit", event => {
    event.preventDefault();
    authError.hidden = true;
    authError.textContent = "";

    if (!loginForm.reportValidity()) return;

    const email = emailInput.value.trim();
    if (!email || !passwordInput.value) {
        authError.textContent = "Enter an email address and password to continue.";
        authError.hidden = false;
        return;
    }

    passwordInput.value = "";
    showPlanner(email);
});

document.getElementById("logoutButton").addEventListener("click", showLanding);
