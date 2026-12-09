const { withPodfile } = require("expo/config-plugins");

const MARKER = "# @generated with-ios-pod-deployment-target-floor";

const SNIPPET = `
    ${MARKER}
    deployment_target = podfile_properties['ios.deploymentTarget']
    if deployment_target
      installer.pods_project.targets.each do |target|
        target.build_configurations.each do |build_config|
          current = build_config.build_settings['IPHONEOS_DEPLOYMENT_TARGET']
          if current.nil? || current.to_f < deployment_target.to_f
            build_config.build_settings['IPHONEOS_DEPLOYMENT_TARGET'] = deployment_target
          end
        end
      end
    end
`;

const withIosPodDeploymentTargetFloor = (config) => {
  return withPodfile(config, (config) => {
    const podfile = config.modResults.contents;
    if (podfile.includes(MARKER)) {
      return config;
    }

    const anchor = "react_native_post_install(";
    const start = podfile.indexOf(anchor);
    if (start === -1) {
      throw new Error(
        "with-ios-pod-deployment-target-floor: react_native_post_install(...) not found in Podfile",
      );
    }

    let depth = 0;
    let end = -1;
    for (let i = start + anchor.length - 1; i < podfile.length; i++) {
      const char = podfile[i];
      if (char === "(") {
        depth += 1;
      } else if (char === ")") {
        depth -= 1;
        if (depth === 0) {
          end = i + 1;
          break;
        }
      }
    }
    if (end === -1) {
      throw new Error(
        "with-ios-pod-deployment-target-floor: could not find end of react_native_post_install(...)",
      );
    }

    let insertAt = end;
    if (podfile[insertAt] === "\n") {
      insertAt += 1;
    }

    config.modResults.contents =
      podfile.slice(0, insertAt) + SNIPPET + podfile.slice(insertAt);
    return config;
  });
};

module.exports = withIosPodDeploymentTargetFloor;
