{ pkgs }:

pkgs.runCommand "container-service-helper-tests" {
  nativeBuildInputs = [ pkgs.python3 ];
} ''
  cp ${../scripts/deploy_container_service.py} deploy_container_service.py
  cp ${./test_deploy_container_service.py} test_deploy_container_service.py
  python -m unittest -v test_deploy_container_service
  touch $out
''
