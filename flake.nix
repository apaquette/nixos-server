{
  description = "Homelab NixOS configuration";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

    nixpkgs-unstable.url = "github:NixOS/nixpkgs/nixos-unstable";

    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    foundryvtt = {
      url = "github:nix-foundryvtt/nix-foundryvtt";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, nixpkgs-unstable, sops-nix, foundryvtt, ... }:
    let
      system = "x86_64-linux";
      lib = nixpkgs.lib;

      pkgs = import nixpkgs {
        inherit system;

        config.allowUnfreePredicate = pkg:
          builtins.elem (nixpkgs.lib.getName pkg) [
            "minecraft-server"
          ];
      };

      unstable = import nixpkgs-unstable {
        inherit system;
      };

      nixosConfiguration = lib.nixosSystem {
        inherit system;

        specialArgs = {
          inherit unstable foundryvtt;
        };

        modules = [
          ./hosts/homelab
          sops-nix.nixosModules.sops
        ];
      };

      # Foundry's installer is proprietary and must be added to the Nix store
      # manually by a licensed user. Use a harmless package substitute when
      # building the host in CI so the rest of the system remains build-tested.
      homelabCiConfiguration = nixosConfiguration.extendModules {
        modules = [
          ({ lib, pkgs, ... }: {
            services.foundryvtt.package = lib.mkForce (
              pkgs.writeShellScriptBin "foundryvtt" ''
                echo "Foundry VTT is intentionally unavailable in CI." >&2
                exit 1
              ''
            );
          })
        ];
      };

      syntheticConfiguration = lib.nixosSystem {
        inherit system;

        modules = [
          ./hosts/synthetic
        ];
      };
    in
    {
      nixosConfigurations = {
        homelab = nixosConfiguration;
        synthetic = syntheticConfiguration;
      };

      checks.${system} = {
        configuration =
          import ./tests/configuration.nix {
            inherit pkgs lib unstable;
            config = nixosConfiguration.config;
          };

        multi-host =
          import ./tests/multi-host.nix {
            inherit pkgs lib;
            homelab = nixosConfiguration;
            synthetic = syntheticConfiguration;
          };

        homelab-vm = import ./tests/vm.nix {
          inherit pkgs lib;
        };

        homelab-system = homelabCiConfiguration.config.system.build.toplevel;
      };
    }
}
