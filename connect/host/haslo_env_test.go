package main

import (
	"os"
	"testing"
)

// TestPermanentFromEnv checks a permanent password hashed by another program (the Linux window in
// Python, connect/linux/test_livepl_connect.py --go): LPC_STALE_HASLO as the app passes it and
// LPC_TEST_HASLO as the password typed by the person. Skipped without these variables.
func TestPermanentFromEnv(t *testing.T) {
	plain := os.Getenv("LPC_TEST_HASLO")
	if plain == "" || os.Getenv("LPC_STALE_HASLO") == "" {
		t.Skip("LPC_TEST_HASLO and LPC_STALE_HASLO not set")
	}
	myPass = "000000"
	permanent = nil
	loadPermanentPassword()
	if permanent == nil {
		t.Fatal("permanent password from the environment was not accepted")
	}
	if !passwordOK(plain) {
		t.Error("the right password is rejected")
	}
	if passwordOK(plain + "x") {
		t.Error("a wrong password is accepted")
	}
}
