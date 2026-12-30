/** Offline alternative for an SDK installation exposing the apksig library without its CLI. */
import com.android.apksig.ApkSigner;
import com.android.apksig.ApkVerifier;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.cert.X509Certificate;
import java.util.Collections;

public final class LocalSigner {
    public static void main(String[] args) throws Exception {
        char[] password = System.getenv("GUIHORIZON_BUILD_PASSWORD").toCharArray();
        KeyStore store = KeyStore.getInstance("PKCS12");
        try (InputStream in = new FileInputStream(args[0])) {
            store.load(in, password);
        }
        X509Certificate cert = (X509Certificate) store.getCertificate("local");
        ApkSigner.SignerConfig signer = new ApkSigner.SignerConfig.Builder(
                "local", (PrivateKey) store.getKey("local", password),
                Collections.singletonList(cert)).build();
        File output = new File(args[2]);
        new ApkSigner.Builder(Collections.singletonList(signer))
                .setInputApk(new File(args[1])).setOutputApk(output).setMinSdkVersion(26)
                .setV1SigningEnabled(false).setV2SigningEnabled(true)
                .setV3SigningEnabled(true).setV4SigningEnabled(false).build().sign();
        ApkVerifier.Result result = new ApkVerifier.Builder(output)
                .setMinCheckedPlatformVersion(26).build().verify();
        if (!result.isVerified() || !result.isVerifiedUsingV2Scheme()
                || !result.getSignerCertificates().equals(Collections.singletonList(cert))) {
            throw new IllegalStateException("APK signature verification failed.");
        }
        System.out.println("APK signature verified with this build's temporary certificate.");
    }
}
