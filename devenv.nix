{ pkgs, ... }:

{
  languages.rust.enable = true;
  languages.python = {
    enable = true;
    uv.enable = true;
  };
}
