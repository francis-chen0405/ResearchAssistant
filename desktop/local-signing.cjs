"use strict";

// Local Apple Silicon test builds use ad-hoc signing. Developer ID signing and
// notarization remain opt-in through release-signing.cjs.
const base = require("./package.json").build;

module.exports = {
  ...base,
  directories: { ...base.directories, output: "dist/local-mac" },
  forceCodeSigning: true,
  mac: {
    ...base.mac,
    identity: "-",
    hardenedRuntime: false,
    notarize: false,
  },
};
