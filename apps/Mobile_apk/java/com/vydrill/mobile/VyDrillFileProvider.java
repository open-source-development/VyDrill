package com.vydrill.mobile;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.util.Base64;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;

/**
 * Read-only provider for app-owned media files.
 *
 * <p>Android 7 and later forbid handing a {@code file://} URI to another
 * application.  This provider converts an app-owned path into a temporary
 * content URI that can safely be granted to a viewer or share target.</p>
 */
public final class VyDrillFileProvider extends ContentProvider {
    public static final String AUTHORITY = "com.vydrill.mobile.files";
    private static final String FILE_PATH = "file";

    @Override
    public boolean onCreate() {
        return true;
    }

    /** Build a content URI for one app-owned file. */
    public static Uri uriFor(Context context, File file) {
        String encoded = Base64.encodeToString(
                file.getAbsolutePath().getBytes(StandardCharsets.UTF_8),
                Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING
        );
        return new Uri.Builder()
                .scheme("content")
                .authority(AUTHORITY)
                .appendPath(FILE_PATH)
                .appendPath(encoded)
                .build();
    }

    /** Guess a MIME type from a file name. */
    public static String mimeType(String name) {
        int dot = name == null ? -1 : name.lastIndexOf('.');
        String extension = dot >= 0 ? name.substring(dot + 1).toLowerCase() : "";
        String type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension);
        if (type != null) {
            return type;
        }
        return "application/octet-stream";
    }

    @Override
    public Cursor query(
            Uri uri,
            String[] projection,
            String selection,
            String[] selectionArgs,
            String sortOrder
    ) {
        File file = fileForUri(uri);
        String[] columns = projection == null
                ? new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}
                : projection;
        MatrixCursor cursor = new MatrixCursor(columns, 1);
        Object[] values = new Object[columns.length];
        for (int index = 0; index < columns.length; index++) {
            String column = columns[index];
            if (OpenableColumns.DISPLAY_NAME.equals(column)) {
                values[index] = file.getName();
            } else if (OpenableColumns.SIZE.equals(column)) {
                values[index] = file.length();
            } else if ("_data".equals(column)) {
                values[index] = null;
            } else {
                values[index] = null;
            }
        }
        cursor.addRow(values);
        return cursor;
    }

    @Override
    public String getType(Uri uri) {
        File file = fileForUri(uri);
        return mimeType(file.getName());
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        File file = fileForUri(uri);
        if (!"r".equals(mode) && !"rw".equals(mode)) {
            throw new FileNotFoundException("VyDrill files are read-only.");
        }
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("VyDrill files are read-only.");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("VyDrill files are read-only.");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("VyDrill files are read-only.");
    }

    private File fileForUri(Uri uri) {
        Context context = getContext();
        if (context == null) {
            throw new IllegalStateException("The VyDrill file provider is not ready.");
        }
        java.util.List<String> segments = uri.getPathSegments();
        if (segments.size() != 2 || !FILE_PATH.equals(segments.get(0))) {
            throw new IllegalArgumentException("Invalid VyDrill file URI.");
        }
        final String path;
        try {
            path = new String(
                    Base64.decode(segments.get(1), Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING),
                    StandardCharsets.UTF_8
            );
        } catch (IllegalArgumentException exc) {
            throw new IllegalArgumentException("Invalid VyDrill file URI.");
        }
        final File file;
        try {
            file = new File(path).getCanonicalFile();
        } catch (IOException exc) {
            throw new IllegalArgumentException("Invalid VyDrill file path.");
        }
        if (!isAllowed(context, file)) {
            throw new IllegalArgumentException("That file is outside VyDrill's app storage.");
        }
        if (!file.isFile()) {
            throw new IllegalArgumentException("The requested file does not exist.");
        }
        return file;
    }

    private boolean isAllowed(Context context, File file) {
        Set<String> allowed = new HashSet<String>();
        addCanonical(allowed, context.getFilesDir());
        addCanonical(allowed, context.getCacheDir());
        addCanonical(allowed, context.getExternalFilesDir(null));
        addCanonical(allowed, context.getExternalCacheDir());
        for (String root : allowed) {
            if (file.getPath().equals(root) || file.getPath().startsWith(root + File.separator)) {
                return true;
            }
        }
        return false;
    }

    private void addCanonical(Set<String> allowed, File directory) {
        if (directory == null) {
            return;
        }
        try {
            allowed.add(directory.getCanonicalPath());
        } catch (IOException ignored) {
        }
    }
}
