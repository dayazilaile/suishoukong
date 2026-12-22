import cn.suishoukong.remote.EndpointAddress;
import java.awt.image.BufferedImage;
import javax.imageio.ImageIO;
import java.io.File;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.common.HybridBinarizer;

public class ConnectionParserTest {
    private static void equal(Object a, Object b) { if (!a.equals(b)) throw new AssertionError(a + " != " + b); }
    public static void main(String[] args) throws Exception {
        equal(EndpointAddress.parse("192.168.1.20").url, "http://192.168.1.20:8765");
        equal(EndpointAddress.parse("https://example.com").url, "https://example.com:443");
        equal(EndpointAddress.parse("fc80::123").url, "http://[fc80::123]:8765");
        equal(EndpointAddress.parse("http://[fe80::123%2512]:9000").url, "http://[fe80::123%2512]:9000");
        equal(EndpointAddress.parse("https://电脑.example").url, "https://xn--wnyy6w.example:443");
        String id = "f24a1225-9334-4cea-bb47-d10f130dc534";
        String link = "suishoukong://connect?address=https%3A%2F%2Fexample.com%3A8765&device=" + id;
        equal(EndpointAddress.parse(link).deviceId, id);
        equal(EndpointAddress.parse(link).url, "https://example.com:8765");
        for (String invalid : new String[]{"http://example.com:0", "127.0.0.1", "localhost", "http://user:pw@example.com",
                "http://example.com/path", "http://example.com#fragment", "http://example.com?query=x", "1.2.3", "999.2.3.4", "[::]", "[::1]", "[ff02::1]",
                "file:///path", link + "&device=" + id, link + "&code=12345678", link.replace("://connect?", "://connect:80?"), "suishoukong://other"}) {
            boolean failed = false;
            try { EndpointAddress.parse(invalid); } catch (Exception expected) { failed = true; }
            if (!failed) throw new AssertionError("Accepted: " + invalid);
        }
        BufferedImage image = ImageIO.read(new File(args[0]));
        int width = image.getWidth(), height = image.getHeight();
        byte[] pixels = new byte[width * height];
        for (int y = 0; y < height; y++) for (int x = 0; x < width; x++) pixels[y * width + x] = (byte)(image.getRGB(x, y) & 255);
        String decoded = new MultiFormatReader().decode(new BinaryBitmap(new HybridBinarizer(
            new PlanarYUVLuminanceSource(pixels, width, height, 0, 0, width, height, false)))).getText();
        equal(EndpointAddress.parse(decoded).deviceId, id);
        equal(EndpointAddress.parse(decoded).url, "https://example.com:8765");
        System.out.println("Passed Android connection parser contracts and actual QR image decoding.");
    }
}
