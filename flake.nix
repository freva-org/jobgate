{
  description = "jobgate: development shell (just, pre-commit, copier, podman-compose)";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };
      in {
        # Python and every tool live in the dev containers; the host only
        # needs what drives them. Docker or podman itself comes from the
        # system configuration.
        devShells.default = pkgs.mkShell {
          packages = [ pkgs.just pkgs.pre-commit pkgs.copier pkgs.podman-compose ];
        };
      });
}
