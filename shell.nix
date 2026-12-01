{ pkgs ? import <nixpkgs> {} }:
pkgs.mkShell {
  # Render pipeline (Pillow must have libraqm for Hebrew) + the xpd web server + tests.
  buildInputs = [
    (pkgs.python3.withPackages (ps: with ps; [ pillow fonttools mistune qrcode aiohttp pytest pytest-aiohttp ]))
    pkgs.zbar   # tests decode printed QR / barcodes
  ];
}
