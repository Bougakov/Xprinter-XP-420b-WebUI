# xpd — the Xprinter XP-420B print server, as a NixOS module.
#
# The code runs from the Nix store (services.xpd.package), so there is no rsync and no /opt: a
# `nixos-rebuild switch` deploys a new version atomically, with rollback. Full procedure and the
# remote-deploy one-liner: README "Deploying".
#
# Flake system config:
#     inputs.xpd.url = "github:bougakov/Xprinter-XP-420b-WebUI";          # or path:/… while developing
#     # ...
#     imports = [ inputs.xpd.nixosModules.default ];   # registers the overlay -> pkgs.xpd
#     services.xpd = { enable = true; lanInterface = "eth0"; };   # set to your LAN interface
#
# Channel system config (no flakes): add an overlay so `pkgs.xpd` exists, then import this file:
#     nixpkgs.overlays = [ (final: prev: {
#       xpd = final.python3.pkgs.callPackage /etc/nixos/xpd/package.nix { };
#     }) ];
#     imports = [ ./xpd/install/xpd.nix ];
#
# LAN only: the firewall opens the port on `lanInterface` alone, and xpd refuses non-private client
# addresses itself (there is no auth). Never route it through a public vhost or tunnel.
{ config, lib, pkgs, ... }:

let
  cfg = config.services.xpd;
in
{
  options.services.xpd = {
    enable = lib.mkEnableOption "the Xprinter XP-420B print server";

    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.xpd;
      defaultText = lib.literalExpression "pkgs.xpd";
      description = "The xpd package to run (see package.nix / the flake overlay).";
    };

    port = lib.mkOption { type = lib.types.port; default = 9999; };
    lanInterface = lib.mkOption {
      type = lib.types.str;
      description = "Interface whose firewall gets the port (the LAN one, never the WAN one).";
    };
    printerHost = lib.mkOption { type = lib.types.str; default = "10.0.0.104"; };
    transport = lib.mkOption {
      type = lib.types.enum [ "auto" "net" "usb" ];
      default = "auto";   # network first, USB fallback
    };
  };

  config = lib.mkIf cfg.enable {
    users.users.xpd = { isSystemUser = true; group = "xpd"; extraGroups = [ "lp" ]; };
    users.groups.xpd = { };

    # usblp node for the XP-420B (2d37:83d7): group lp, stable /dev/xprinter symlink.
    services.udev.extraRules = ''
      SUBSYSTEM=="usbmisc", KERNEL=="lp[0-9]*", ATTRS{idVendor}=="2d37", ATTRS{idProduct}=="83d7", GROUP="lp", MODE="0660", SYMLINK+="xprinter"
    '';

    networking.firewall.interfaces.${cfg.lanInterface}.allowedTCPPorts = [ cfg.port ];

    environment.etc."xpd/config.toml".text = ''
      [server]
      port = ${toString cfg.port}

      [printer]
      transport = "${cfg.transport}"
      host = "${cfg.printerHost}"
      usb = "/dev/xprinter"

      [state]
      dir = "/var/lib/xpd"
    '';

    systemd.services.xpd = {
      description = "Xprinter XP-420B print server (xpd)";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      # Restart on a config change too: the service reads /etc/xpd/config.toml only at start, so
      # without this a changed port/printerHost/transport would need a manual `systemctl restart`.
      restartTriggers = [ config.environment.etc."xpd/config.toml".source ];
      environment.PYTHONUNBUFFERED = "1";
      serviceConfig = {
        ExecStart = "${lib.getExe cfg.package} --config /etc/xpd/config.toml";
        User = "xpd";
        Group = "xpd";
        SupplementaryGroups = [ "lp" ];
        StateDirectory = "xpd";
        Restart = "on-failure";
        RestartSec = 3;
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
      };
    };
  };
}
