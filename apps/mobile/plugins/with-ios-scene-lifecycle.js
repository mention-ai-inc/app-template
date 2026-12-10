const {
  IOSConfig,
  withAppDelegate,
  withInfoPlist,
} = require("expo/config-plugins");

const MARKER = "var launchOptions: [UIApplication.LaunchOptionsKey: Any]?";

const SCENE_DELEGATE = `import React
import UIKit

@objc(SceneDelegate)
class SceneDelegate: UIResponder, UIWindowSceneDelegate {
  var window: UIWindow?

  func scene(
    _ scene: UIScene,
    willConnectTo session: UISceneSession,
    options connectionOptions: UIScene.ConnectionOptions
  ) {
    guard let windowScene = scene as? UIWindowScene,
      let appDelegate = UIApplication.shared.delegate as? AppDelegate,
      let factory = appDelegate.reactNativeFactory
    else {
      return
    }

    let window = UIWindow(windowScene: windowScene)
    self.window = window
    appDelegate.window = window

    var launchOptions = appDelegate.launchOptions ?? [:]
    if let url = connectionOptions.urlContexts.first?.url {
      launchOptions[.url] = url
    }

    factory.startReactNative(
      withModuleName: "main",
      in: window,
      launchOptions: launchOptions)

    for context in connectionOptions.urlContexts {
      _ = appDelegate.application(
        UIApplication.shared,
        open: context.url,
        options: [:])
    }
    for activity in connectionOptions.userActivities {
      _ = appDelegate.application(
        UIApplication.shared,
        continue: activity,
        restorationHandler: { _ in })
    }
  }

  func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
    guard let appDelegate = UIApplication.shared.delegate as? AppDelegate else {
      return
    }
    for context in URLContexts {
      _ = appDelegate.application(
        UIApplication.shared,
        open: context.url,
        options: [:])
    }
  }

  func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
    guard let appDelegate = UIApplication.shared.delegate as? AppDelegate else {
      return
    }
    _ = appDelegate.application(
      UIApplication.shared,
      continue: userActivity,
      restorationHandler: { _ in })
  }
}
`;

const WINDOW_BLOCK = /#if os\(iOS\) \|\| os\(tvOS\)\n[\s\S]*?#endif\n/;

const withSceneManifest = (config) => {
  return withInfoPlist(config, (config) => {
    config.modResults.UIApplicationSceneManifest = {
      UIApplicationSupportsMultipleScenes: false,
      UISceneConfigurations: {
        UIWindowSceneSessionRoleApplication: [
          {
            UISceneConfigurationName: "Default Configuration",
            UISceneDelegateClassName: "$(PRODUCT_MODULE_NAME).SceneDelegate",
          },
        ],
      },
    };
    return config;
  });
};

const withSceneAppDelegate = (config) => {
  return withAppDelegate(config, (config) => {
    if (config.modResults.language !== "swift") {
      throw new Error(
        "with-ios-scene-lifecycle: only Swift AppDelegates are supported",
      );
    }

    let src = config.modResults.contents;
    if (src.includes(MARKER)) {
      return config;
    }

    if (!src.includes("var reactNativeFactory: RCTReactNativeFactory?")) {
      throw new Error(
        "with-ios-scene-lifecycle: reactNativeFactory property not found in AppDelegate.swift",
      );
    }

    src = src.replace(
      "var reactNativeFactory: RCTReactNativeFactory?",
      `var reactNativeFactory: RCTReactNativeFactory?\n  ${MARKER}`,
    );

    if (!WINDOW_BLOCK.test(src)) {
      throw new Error(
        "with-ios-scene-lifecycle: window setup block not found in AppDelegate.swift",
      );
    }
    src = src.replace(WINDOW_BLOCK, "    self.launchOptions = launchOptions\n");

    config.modResults.contents = src;
    return config;
  });
};

const withSceneDelegateFile = (config) => {
  return IOSConfig.XcodeProjectFile.withBuildSourceFile(config, {
    filePath: "SceneDelegate.swift",
    contents: SCENE_DELEGATE,
    overwrite: true,
  });
};

const withIosSceneLifecycle = (config) => {
  config = withSceneManifest(config);
  config = withSceneAppDelegate(config);
  config = withSceneDelegateFile(config);
  return config;
};

module.exports = withIosSceneLifecycle;
