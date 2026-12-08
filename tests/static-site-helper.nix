{ pkgs }:

pkgs.runCommand "static-site-helper-tests" {
  nativeBuildInputs = [ pkgs.python3 ];
} ''
  cp \${../scripts/publish_static_site.py} publish_static_site.py
  cp \${./test_publish_static_site.py} test_publish_static_site.py
  python -m unittest -v test_publish_static_site
  touch $out
''
