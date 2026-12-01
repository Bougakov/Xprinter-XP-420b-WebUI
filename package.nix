# The xpd print server as a Nix package (a buildPythonApplication derivation).
#
# Build it on its own:        nix build .#xpd            (flake)
#                             nix-build                  (channels; see default.nix)
# Use it from the module:     services.xpd.package       (defaults to this, via the overlay)
#
# callPackage this from the *python* package set so the build helpers and libraries resolve, e.g.
#   pkgs.python3.pkgs.callPackage ./package.nix { }
# zbar (a non-Python test dependency) is picked up from the top-level package set automatically.
{ lib
, buildPythonApplication
, setuptools
, aiohttp
, pillow
, mistune
, qrcode
, fonttools
, pytestCheckHook
, pytest-aiohttp
, zbar
}:

buildPythonApplication {
  pname = "xpd";
  version = "0.1.0";
  pyproject = true;

  # Only the sources that matter for the build/runtime; keep scratch dirs out of the store.
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./README.md
      ./xpd
      ./tests
      ./pytest.ini
    ];
  };

  build-system = [ setuptools ];

  dependencies = [ aiohttp pillow mistune qrcode fonttools ];

  nativeCheckInputs = [ pytestCheckHook pytest-aiohttp zbar ];

  # Proves the vendored engine and its font/web data are all present in the store output.
  pythonImportsCheck = [ "xpd" "xpd.render" "xpd.xprender" "xpd.thermald.render.blocks" ];

  meta = {
    description = "Web UI and LAN print server for the Xprinter XP-420B thermal label printer";
    homepage = "https://github.com/bougakov/Xprinter-XP-420b-WebUI";
    license = lib.licenses.mit;          # code; bundled fonts are OFL / Bitstream-Vera, see LICENSE
    mainProgram = "xpd";
    platforms = lib.platforms.linux;
  };
}
