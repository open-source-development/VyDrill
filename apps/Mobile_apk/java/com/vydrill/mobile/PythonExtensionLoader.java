package com.vydrill.mobile;

import android.content.Context;
import android.os.Build;
import android.util.Log;

import org.kivy.android.PythonActivity;

import java.io.File;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/**
 * Loads Python extension modules in Android's application linker namespace.
 *
 * <p>Android API 21 and 22 load a data-directory extension with a linker
 * namespace that cannot resolve the application copy of {@code libpython}.
 * Python subsequently imports that extension through {@code dlopen}, which
 * fails with a misleading missing-library error.  Loading the extensions via
 * {@link System#load(String)} places them in the same classloader namespace as
 * the bundled CPython runtime, so their dependencies and later imports
 * resolve correctly.</p>
 *
 * <p>Newer Android releases already support this layout and need no special
 * handling.</p>
 */
final class PythonExtensionLoader {
    private static final String TAG = "VyDrillPython";

    /** API 22 is the last release without modern application linker namespaces. */
    private static final int LAST_LEGACY_NAMESPACE_API = 22;

    private PythonExtensionLoader() {
    }

    /**
     * Prepare API 21/22 before python-for-android starts the interpreter.
     *
     * @param context activity context used to locate the native libraries
     * @param appRoot extracted Python bundle root
     */
    static void prepare(Context context, File appRoot) {
        if (Build.VERSION.SDK_INT > LAST_LEGACY_NAMESPACE_API) {
            return;
        }

        File nativeDirectory = new File(context.getApplicationInfo().nativeLibraryDir);
        File pythonLibrary = findPythonLibrary(nativeDirectory);
        if (pythonLibrary == null) {
            throw new UnsatisfiedLinkError(
                    "VyDrill's CPython runtime is missing from " + nativeDirectory
            );
        }

        // CPython 3.14's ctypes module reopens libpython by SONAME on Android.
        // API 21/22 cannot perform that lookup from an extension namespace, so
        // provide the runtime's absolute path.  The local Python recipe makes
        // ctypes consume this variable.
        PythonActivity.nativeSetenv(
                "ANDROID_LIBPYTHON",
                pythonLibrary.getAbsolutePath()
        );

        File modulesDirectory = new File(appRoot, "_python_bundle/modules");
        if (!modulesDirectory.isDirectory()) {
            throw new UnsatisfiedLinkError(
                    "VyDrill's Python extension directory is missing: " + modulesDirectory
            );
        }

        Set<String> loadedPaths = new HashSet<String>();
        int loaded = loadSharedObjects(modulesDirectory, loadedPaths, true);
        loaded += loadSharedObjects(
                new File(appRoot, "_python_bundle/site-packages"),
                loadedPaths,
                false
        );
        Log.i(TAG, "Preloaded " + loaded + " Python extensions for Android API "
                + Build.VERSION.SDK_INT);
    }

    /** Find the bundled shared CPython runtime in the selected ABI directory. */
    private static File findPythonLibrary(File nativeDirectory) {
        File[] libraries = nativeDirectory.listFiles();
        if (libraries == null) {
            return null;
        }
        Arrays.sort(libraries);

        File fallback = null;
        for (File library : libraries) {
            String name = library.getName();
            if (!name.startsWith("libpython") || !name.endsWith(".so")) {
                continue;
            }
            if (name.equals("libpython3.14.so")) {
                return library;
            }
            if (fallback == null) {
                fallback = library;
            }
        }
        return fallback;
    }

    /** Recursively preload every packaged Python shared object. */
    private static int loadSharedObjects(
            File directory,
            Set<String> loadedPaths,
            boolean required
    ) {
        File[] entries = directory.listFiles();
        if (entries == null) {
            return 0;
        }
        Arrays.sort(entries);

        int loaded = 0;
        for (File entry : entries) {
            if (entry.isDirectory()) {
                loaded += loadSharedObjects(entry, loadedPaths, required);
                continue;
            }
            if (!entry.getName().endsWith(".so")) {
                continue;
            }

            String path = entry.getAbsolutePath();
            if (!loadedPaths.add(path)) {
                continue;
            }
            try {
                System.load(path);
                Log.d(TAG, "Loaded Python extension " + entry.getName());
                loaded++;
            } catch (UnsatisfiedLinkError error) {
                if (required) {
                    throw new UnsatisfiedLinkError(
                            "Could not preload Python extension " + path + ": "
                                    + error.getMessage()
                    );
                }
                // Site-package extensions are optional until Python imports
                // them.  One p4a module (android billing) omits its libmain
                // dependency, so retain the normal import-time error while
                // allowing the rest of the application to start.
                Log.w(TAG, "Optional Python extension was not preloaded: "
                        + entry.getName() + ": " + error.getMessage());
            }
        }
        return loaded;
    }
}
