{
  description = "xpd — web UI and LAN print server for the Xprinter XP-420B thermal printer";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      # Adds `pkgs.xpd`. The NixOS module below pulls this in automatically; for plain nix-build
      # /nix-shell on a channel system see default.nix / shell.nix, which don't need the overlay.
      overlays.default = final: prev: {
        xpd = final.python3.pkgs.callPackage ./package.nix { };
      };

      packages = forAllSystems (pkgs: rec {
        xpd = pkgs.python3.pkgs.callPackage ./package.nix { };
        default = xpd;
      });

      # Import into a host config and set `services.xpd.enable = true`. This wrapper registers the
      # overlay so `services.xpd.package` has its default (pkgs.xpd) without any extra wiring.
      nixosModules.default = { ... }: {
        imports = [ ./install/xpd.nix ];
        nixpkgs.overlays = [ self.overlays.default ];
      };
      nixosModules.xpd = self.nixosModules.default;

      devShells = forAllSystems (pkgs: {
        default = import ./shell.nix { inherit pkgs; };
      });

      # `nix flake check` builds the package and runs its test suite.
      checks = forAllSystems (pkgs: { xpd = self.packages.${pkgs.system}.xpd; });
    };
}
