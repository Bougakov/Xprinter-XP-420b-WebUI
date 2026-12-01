# Channel (non-flake) entry point:  nix-build   ->  ./result/bin/xpd
# Uses <nixpkgs> from your channels; the flake (flake.nix) pins its own nixpkgs instead.
{ pkgs ? import <nixpkgs> { } }:
pkgs.python3.pkgs.callPackage ./package.nix { }
