# Evidentia

**Kiến trúc dữ liệu agent-native, trong đó mọi dữ kiện đều là bằng chứng**

*An agent-native data architecture where every fact is evidence*

Ứng dụng đầu tiên: **Evidentia Investigations**

---

## Tóm tắt

Tác tử AI đang chuyển từ vai trò trả lời câu hỏi sang vai trò tự thực hiện công việc. Trong khi đó, hạ tầng dữ liệu mà tác tử phải làm việc trên đó vẫn được thiết kế cho con người và cho các ứng dụng có logic định trước. Hạ tầng ấy ngầm giả định rằng người đọc tự biết dữ liệu nào là sự thật, dữ liệu nào là phỏng đoán, tại thời điểm nào, và mình được phép biết những gì. Con người bù đắp các giả định này bằng kinh nghiệm; tác tử thì không. Hệ quả là tác tử có thể bịa dữ kiện, nhầm suy luận thành sự thật, dùng thông tin chưa tồn tại tại thời điểm quyết định, hoặc bị điều khiển bởi chính dữ liệu mà nó đọc.

Đề xuất này trình bày **Evidentia**, một kiến trúc dữ liệu được thiết kế lại từ đầu cho tác tử. Luận điểm trung tâm là: *độ tin cậy của tác tử phải được bảo đảm bằng các bất biến do hạ tầng cưỡng chế tại thời điểm ghi và tại cổng ra, thay vì bằng lời chỉ dẫn mà mô hình được kỳ vọng sẽ tuân theo*. Evidentia cưỡng chế bốn nhóm bất biến: thời điểm hiểu biết, loại khẳng định, nguồn gốc dẫn xuất, và nhãn bảo vệ cùng ngăn truy cập. Trên nền đó, tác tử chỉ hành động qua công cụ tất định, chỉ phát biểu bằng khẳng định có kiểu phát lại được, và chỉ đề xuất; con người giữ thẩm quyền quyết định.

Kiến trúc được kiểm nghiệm trên một bài toán có yêu cầu giải trình khắt khe: điều tra tài chính. **Evidentia Investigations** là ứng dụng đầu tiên, trong đó AI tự phát hiện, tự điều tra và lập hồ sơ. Đề xuất đi kèm một thiết kế đánh giá tách riêng đóng góp của kiến trúc khỏi đóng góp của mô hình, với đối chứng mạnh và ngưỡng bác bỏ công bố trước.

**Từ khóa:** kiến trúc agent-native; tác tử AI đáng tin cậy; nguồn gốc dữ liệu; dữ liệu hai trục thời gian; bất biến cưỡng chế; con người trong vòng quyết định; công nghệ tài chính.

---

## 1. Bối cảnh

### 1.1. Từ trợ lý sang tác tử

Thế hệ ứng dụng AI đầu tiên trong doanh nghiệp là trợ lý: con người hỏi, mô hình trả lời, con người tự kiểm tra. Thế hệ tiếp theo là tác tử: hệ thống tự lập kế hoạch, gọi công cụ, kết hợp nhiều nguồn dữ liệu và đưa ra đề xuất có hệ quả thực tế. Một công trình gần đây về hệ dữ liệu nhận định rằng tác tử nhiều khả năng sẽ trở thành loại tải công việc chủ đạo, và lập luận rằng hệ dữ liệu cần thích ứng để hỗ trợ tác tử một cách tự nhiên hơn [1].

Sự chuyển dịch này làm thay đổi bản chất của yêu cầu đặt ra cho dữ liệu. Với trợ lý, dữ liệu sai dẫn tới một câu trả lời sai mà con người còn có thể nhận ra. Với tác tử, dữ liệu sai đi qua nhiều bước suy luận, trở thành tiền đề cho bước sau, rồi xuất hiện trong một đề xuất có vẻ hợp lý. Sai sót không còn nằm ở một câu trả lời, mà lan theo cả chuỗi lập luận.

### 1.2. Hạ tầng dữ liệu hiện nay được thiết kế cho ai

Kho dữ liệu cổ điển phục vụ hai loại người dùng: ứng dụng có logic viết sẵn và chuyên viên có nghiệp vụ. Nó dựa trên những giả định ngầm vốn hợp lý với hai loại người dùng đó nhưng không còn đúng với tác tử.

| Giả định của hạ tầng cổ điển | Vì sao đúng với con người | Vì sao sai với tác tử |
| --- | --- | --- |
| Trạng thái hiện tại là đủ | Chuyên viên nhớ hoặc hỏi lại được lịch sử | Tác tử kết luận trên dữ liệu hôm nay về một quyết định của hôm qua, vô tình nhìn thấy tương lai |
| Người đọc phân biệt được sự thật và ước đoán | Chuyên viên biết cột nào do mô hình tính ra | Với tác tử, mọi giá trị đọc được đều giống nhau về độ tin cậy |
| Quan hệ nhân quả nằm trong đầu người dùng | Chuyên viên biết báo cáo này dựa trên số liệu nào | Khi dữ liệu nguồn bị đính chính, không có gì báo rằng kết luận cũ đã lung lay |
| Phân quyền theo bảng và vai trò là đủ | Con người hiểu bối cảnh và chịu trách nhiệm cá nhân | Tác tử ghép nhiều mảnh được phép đọc thành điều không được phép biết |
| Dữ liệu là dữ liệu | Con người không làm theo một dòng ghi chú lạ | Ứng dụng tích hợp mô hình ngôn ngữ làm mờ ranh giới giữa dữ liệu và chỉ dẫn [2] |
| Kết quả truy vấn tự nó có nghĩa | Chuyên viên biết tập kết quả rỗng vì thiếu dữ liệu hay vì không có thật | Tác tử dễ suy "không thấy" thành "không có" |

### 1.3. Những lỗi có tính hệ thống

Khi đặt tác tử lên nền dữ liệu như vậy, sáu loại lỗi xuất hiện một cách có hệ thống, không phụ thuộc vào việc mô hình cụ thể giỏi tới đâu:

1. **Bịa dữ kiện:** phát biểu điều không có trong dữ liệu. Hiện tượng ảo giác dữ kiện đã được ghi nhận khi dùng mô hình ngôn ngữ cho tường thuật tuân thủ tài chính [3].
2. **Nâng cấp suy luận thành sự thật:** kết quả của một mô hình được bước sau dùng như một quan sát.
3. **Rò rỉ thời gian:** dùng thông tin chưa được biết tại thời điểm quyết định.
4. **Kết luận mồ côi:** kết luận tiếp tục tồn tại sau khi căn cứ của nó bị đính chính.
5. **Chọn lọc bằng chứng:** trích dẫn đúng nhưng chỉ chọn những dòng ủng hộ.
6. **Vượt quyền và bị thao túng:** tiết lộ điều không được phép, hoặc làm theo chỉ dẫn cài trong dữ liệu.

Mô hình mạnh hơn có thể làm giảm tần suất của các lỗi này, nhưng không đưa ra một **bảo đảm**. Ở những lĩnh vực mà hậu quả do người khác gánh chịu, tần suất thấp không thay thế được bảo đảm.

### 1.4. Vì sao tài chính là phép thử thích hợp

Dịch vụ tài chính hội tụ đủ các điều kiện làm lộ khiếm khuyết của hạ tầng cổ điển: dữ liệu thường xuyên đến muộn, bị hoàn trả, tra soát và đính chính; danh tính bị gộp và tách; thông tin phân mảnh giữa nhiều tổ chức; có đối tượng chủ động đánh lừa hệ thống; và mọi quyết định bất lợi với khách hàng đều phải giải trình. Một kiến trúc đứng vững trong bối cảnh này có cơ sở để áp dụng cho những lĩnh vực ít khắt khe hơn.

---

## 2. Các hướng tiếp cận hiện có và khoảng trống

| Hướng tiếp cận | Đóng góp | Phần còn bỏ ngỏ |
| --- | --- | --- |
| **Gắn AI lên hệ thống sẵn có** (trợ lý, truy hồi tăng cường, gọi hàm trên kho dữ liệu) | Triển khai nhanh, tận dụng hệ thống cũ | Thừa hưởng toàn bộ giả định ở mục 1.2 |
| **Ràng buộc bằng chỉ dẫn và bộ lọc** | Giảm hành vi ngoài ý muốn | Phụ thuộc vào việc mô hình tuân thủ; không cho bảo đảm |
| **Hệ đa tác tử** có tác tử kiểm tra chéo [3] | Chia việc, phát hiện một phần lỗi của nhau | Tác tử kiểm tra đọc cùng nền dữ liệu nên có thể mắc cùng lỗi |
| **Hệ dữ liệu ưu tiên tác tử** [1] | Nhìn nhận tác tử là loại tải mới; đề xuất hướng mới cho giao diện truy vấn, xử lý truy vấn, lưu trữ, giao dịch và bộ nhớ của tác tử | Trọng tâm là phục vụ tải; trách nhiệm giải trình của kết luận mà tác tử đưa ra không phải đối tượng chính |
| **An toàn theo thiết kế cho tác tử** [4] | Tách luồng điều khiển và luồng dữ liệu từ truy vấn đáng tin cậy, gắn năng lực lên giá trị; không sửa mô hình | Trọng tâm là an toàn khi thực thi từng truy vấn; không hướng tới tri thức được nhiều người và nhiều tác tử tích lũy qua thời gian |
| **Dữ liệu hai trục thời gian** [5] và **mô hình nguồn gốc dữ liệu** [6] | Nền tảng lý thuyết vững để biểu diễn thời gian và xuất xứ | Cung cấp cách *biểu diễn*. Chẳng hạn, đặc tả PROV-DM định nghĩa các khái niệm nguồn gốc mà không đi vào cách chúng được áp dụng [6]; bảo đảm chúng luôn được dùng đúng là việc của từng hệ thống |

Các thành tố riêng lẻ (nhật ký sự kiện, hai trục thời gian, nguồn gốc dữ liệu, phân quyền theo nhãn) đều đã tồn tại, và Evidentia kế thừa chúng. Khoảng trống nằm ở chỗ: **trong phạm vi các công trình đã khảo sát, chưa hướng nào biến các tính chất đó thành điều kiện bắt buộc, áp dụng đồng thời cho mọi thứ tác tử đọc, viết và tiết lộ**. Có trường dữ liệu là một chuyện; tác tử không thể bỏ qua trường đó là chuyện khác. Đề xuất này nói về vế thứ hai.

---

## 3. Agent-native: định nghĩa, luận điểm và đóng góp

### 3.1. Thế nào là kiến trúc agent-native

Đề xuất phân biệt *có dùng AI* với *agent-native*. Một kiến trúc dữ liệu được coi là agent-native khi thỏa sáu tiêu chí:

| Tiêu chí | Yêu cầu |
| --- | --- |
| **Đọc được có nghĩa** | Mỗi dữ kiện tự mang đủ ngữ cảnh để tác tử hiểu đúng: thời điểm, loại, nguồn gốc, mức nhạy cảm |
| **Hành động có biên** | Tác tử chỉ tác động tới thế giới qua công cụ có hợp đồng, có phạm vi và ngân sách |
| **Phát biểu kiểm chứng được** | Mọi khẳng định phát lại được bằng máy, độc lập với mô hình đã đưa ra nó |
| **Cưỡng chế, không quy ước** | Vi phạm bị hạ tầng từ chối, không phụ thuộc thiện chí của tác tử hay của người viết công cụ |
| **Trách nhiệm quy được** | Biết rõ máy, người hay tổ chức nào đã tạo ra điều gì, dựa trên gì |
| **Tiến hóa có kiểm soát** | Hệ thống học và mở rộng mà không sửa lõi, và con người giữ quyền chấp nhận tri thức mới |

### 3.2. Kiến trúc cổ điển gắn AI và kiến trúc agent-native

| Khía cạnh | Cổ điển có gắn AI | Evidentia |
| --- | --- | --- |
| Đơn vị dữ liệu | Bản ghi trạng thái | Sự kiện bất biến mang phong bì bằng chứng |
| Thời gian | Chủ yếu là lúc sự việc xảy ra | Lúc xảy ra và lúc hệ thống biết; mọi lần đọc đều neo vào một thời điểm |
| Suy luận của máy | Ghi vào cột như mọi giá trị khác | Không thể được ghi thành quan sát |
| Truy cập của tác tử | Truy vấn trực tiếp, hoặc hàm tùy biến | Công cụ tất định trả kết quả kèm con trỏ bằng chứng |
| Phát biểu của tác tử | Văn xuôi có trích dẫn | Khẳng định có kiểu, được phát lại trước khi tới con người |
| Quyền hạn | Theo bảng và vai trò | Theo thuộc tính và theo ngăn, kiểm tại cổng ra |
| Khi dữ liệu bị đính chính | Kết luận cũ không hay biết | Kết luận phụ thuộc được tự động xét lại |
| Vai trò con người | Vận hành và đặt câu hỏi | Thẩm định và quyết định |
| Mở rộng | Sửa mã | Cắm thêm gói tri thức có phiên bản |

### 3.3. Luận điểm

> **Luận điểm 1 (kiến trúc).** Khi dữ liệu đến muộn, bị đính chính hoặc bị gộp danh tính sai, việc cưỡng chế các bất biến của bằng chứng ở tầng hạ tầng làm giảm sai số quyết định so với *cùng tác tử, cùng công cụ, cùng bộ kiểm chứng* chạy trên một kho dữ liệu cổ điển mạnh.
>
> **Luận điểm 2 (tác tử trên kiến trúc).** Trên nền kiến trúc này, tác tử được trao quyền suy luận có kiểm soát tạo ra giá trị mà một hệ thống chạy đầy đủ mọi công cụ tất định nhưng không có suy luận không đạt được, và không làm phát sinh dữ kiện bịa đặt.

Hai luận điểm được đo riêng và có thể bị bác bỏ riêng (mục 9).

### 3.4. Đóng góp

1. Một **định nghĩa có tiêu chí** cho kiến trúc dữ liệu agent-native.
2. **Bốn nhóm bất biến bằng chứng** được cưỡng chế đồng thời tại thời điểm ghi và tại cổng ra, trên một phong bì thống nhất.
3. **Khẳng định có kiểu phát lại được**, kèm kỷ luật phân biệt "không thấy" với "không có".
4. **Cơ chế phán quyết lệch chuẩn (override)**: trao quyền suy luận cho tác tử mà không cho tác tử tự chấm điểm.
5. **Ngăn truy cập lan theo tham chiếu**, bảo vệ cả việc *một quá trình xử lý có tồn tại*.
6. **Cộng tác liên tổ chức giữa các tác tử** với mức tiết lộ định lượng.
7. **Phương pháp đánh giá tách công của kiến trúc khỏi công của mô hình**, gồm kiểm thử đột biến.

---

## 4. Kiến trúc Evidentia

### 4.1. Nguyên tắc

Mười hai nguyên tắc dẫn dắt mọi quyết định thiết kế, gom thành bốn nhóm.

| Nhóm | Nguyên tắc |
| --- | --- |
| **Bằng chứng** | Sự kiện là nguồn sự thật; hai trục thời gian; mọi dữ kiện có nguồn gốc; tách quan sát khỏi suy luận |
| **Quyền hạn** | Nhãn nhạy cảm và chia sẻ gắn ở cấp thuộc tính; mọi cuộc xử lý có cơ sở, phạm vi và ngân sách; tác tử chỉ nói điều công cụ đã trả và chỉ đề xuất |
| **Thẩm quyền con người** | Phát hiện dấu hiệu, không phán quyết; chỉ con người tạo được kết luận xử lý |
| **Khả năng phát triển** | Liên tổ chức là lõi; trung lập với loại hình tổ chức; tri thức nghiệp vụ là dữ liệu cắm vào được; chính sách là cấu hình có phiên bản |

### 4.2. Tổng thể năm tầng

| Tầng | Trách nhiệm | Bảo đảm mà tầng cung cấp | Dùng LLM |
| --- | --- | --- | --- |
| **L4. Thẩm định và kiểm toán** | Con người duyệt, quyết định, phê duyệt hành động | Mọi quyết định có người chịu trách nhiệm và phát lại được | Không |
| **L3. Tác tử và công cụ** | Suy luận, thử giả thuyết, phản biện, đề xuất | Mọi phát biểu đều kiểm chứng được; mọi hành động đều có biên | Có, trong khuôn khổ |
| **L2. Phát hiện** | Nhận tín hiệu, gom thành đối tượng xử lý | Tái lập được, giải thích được | Không |
| **L1. Đồ thị tri thức theo thời gian** | Biểu diễn thực thể và quan hệ | Phép chiếu có phiên bản, tái dựng được tại mọi thời điểm | Không |
| **L0. Sổ cái sự kiện** | Lưu mọi dữ kiện | Bất biến, có thứ tự, không mất dấu vết | Không |

Sự phân tầng thể hiện một lựa chọn căn bản: **mô hình ngôn ngữ chỉ hiện diện ở một tầng**. Bốn tầng còn lại là tất định. Nhờ vậy, phần khó dự đoán của hệ thống được bao quanh bởi những phần kiểm soát được, và có thể thay mô hình mà không làm thay đổi các bảo đảm.

Kiến trúc tách **lõi** khỏi **tri thức miền**. Lõi gồm sổ cái, đồ thị, khung công cụ, vòng đời, bộ kiểm chứng và quy trình thẩm định; lõi không chứa hiểu biết về bất kỳ nghiệp vụ cụ thể nào. Mô hình khái niệm hiện có 35 loại thực thể và 93 loại sự kiện, trong đó 64 sự kiện tạo thành lõi của giai đoạn đầu.

### 4.3. L0 – Sổ cái và phong bì bằng chứng

Mọi dữ kiện, dù do hệ thống nguồn, mô hình, tác tử hay con người tạo ra, đều đi vào sổ dưới dạng sự kiện bất biến. Sai sót được sửa bằng sự kiện đính chính; dữ kiện cũ không bị ghi đè.

Mỗi sự kiện mang cùng một **phong bì**:

| Thành phần | Trường | Ý nghĩa với tác tử |
| --- | --- | --- |
| Thời gian | lúc xảy ra, lúc ghi nhận, vị trí trong sổ | Neo mọi lần đọc vào đúng một trạng thái của tri thức |
| Nhận thức | loại khẳng định, độ tin cậy | Phân biệt quan sát, suy luận và xác nhận |
| Nguồn gốc | hệ thống nguồn, tác nhân, dữ kiện đầu vào | Truy ngược tới dữ kiện gốc |
| Bối cảnh | mã tương quan, mã nguyên nhân | Nối các sự kiện thuộc cùng một luồng |
| Bảo vệ | mức nhạy cảm, mức chia sẻ, ngăn truy cập, lối phát hành | Quyết định ai được biết và điều gì được rời đi |
| Tác giả | hệ thống, bên ngoài, tác tử, con người | Ngăn văn bản của người ngoài trở thành chỉ dẫn |

Vì phong bì là thống nhất, các bất biến được kiểm ở một nơi và áp dụng cho mọi loại dữ kiện, kể cả những loại được bổ sung sau này.

### 4.4. Bốn nhóm bất biến

Đây là phần cốt lõi của đề xuất. Với mỗi nhóm, hạ tầng **từ chối** thao tác vi phạm thay vì cảnh báo.

**Bất biến thứ nhất: thời điểm hiểu biết (`as_of`).** Mọi công cụ bắt buộc lọc dữ liệu theo thời điểm, và bằng chứng không được có thời điểm ghi nhận muộn hơn thời điểm dữ liệu của lần gọi. *Ví dụ:* một khoản hoàn tiền xảy ra ngày 1 nhưng ngày 6 mới được ghi nhận. Hồ sơ lập ngày 3 khi được phát lại vẫn cho đúng kết luận của ngày 3, và hệ thống biết rằng kể từ ngày 6 kết luận đó cần được xem xét lại. Kho chỉ giữ trạng thái hiện tại không trả lời được cả hai điều này.

**Bất biến thứ hai: loại khẳng định (`assertion`).** Mỗi dữ kiện là *quan sát*, *suy luận* hoặc *xác nhận của con người*. Tác tử và mô hình không thể ghi ra quan sát. *Ví dụ:* "hai tài khoản cùng người điều khiển" là suy luận có độ tin cậy, không phải sự thật. Mọi kết luận dựa trên nó phải kế thừa tính không chắc chắn đó, và phải chịu được phép thử bỏ đi các liên kết yếu.

**Bất biến thứ ba: nguồn gốc dẫn xuất (`derived_from`).** Dữ kiện suy luận phải trỏ về đầu vào. Khi đầu vào bị đính chính, hệ thống tìm ra các kết luận phụ thuộc và tính lại chúng. *Ví dụ:* một liên kết danh tính bị tách lại sẽ kích hoạt việc xét lại những kết luận đã dựa vào nó, thay vì để chúng tồn tại như kết luận mồ côi.

**Bất biến thứ tư: nhãn bảo vệ và ngăn truy cập.** Nhãn nhạy cảm (S0–S3) và nhãn chia sẻ (T0–T3) gắn ở cấp thuộc tính. Độc lập với chúng, **ngăn** cho biết ai được biết rằng một quá trình xử lý đang tồn tại. Ngăn tự lan theo tham chiếu: dữ kiện nào trỏ tới quá trình xử lý thì thuộc ngăn của quá trình đó. Dữ kiện chỉ rời ngăn bằng bốn lối được định nghĩa tường minh: hành động đã phê duyệt, phát hành dạng tổng hợp, phép chiếu đã giả danh cho mô hình ngôn ngữ, và số đếm lịch sử. *Ví dụ:* một tác tử chăm sóc khách hàng có quyền đọc thông tin khách hàng vẫn không thể biết khách hàng đó đang được xem xét.

| Lỗi hệ thống (mục 1.3) | Cơ chế xử lý chính |
| --- | --- |
| Bịa dữ kiện | Con trỏ bằng chứng và bộ kiểm chứng (4.6) |
| Nâng cấp suy luận thành sự thật | Bất biến loại khẳng định |
| Rò rỉ thời gian | Bất biến thời điểm hiểu biết |
| Kết luận mồ côi | Bất biến nguồn gốc dẫn xuất |
| Chọn lọc bằng chứng | Khẳng định có kiểu tính trên toàn bộ kết quả (4.6) |
| Vượt quyền và bị thao túng | Nhãn, ngăn, cổng ra; nhãn tác giả (4.4, 4.7) |

### 4.5. L1 và L2 – Đồ thị tri thức và tầng phát hiện

Đồ thị là phép chiếu từ sổ cái, không phải một nguồn sự thật thứ hai. Mỗi phép chiếu có phiên bản, và bằng chứng trỏ tới một cạnh *tại đúng phiên bản* đã dùng, nên kết luận cũ phát lại được ngay cả khi đồ thị đã thay đổi.

Đồ thị cũng là nơi áp dụng kỷ luật với những đại lượng mang tính quy ước. Một ví dụ là quan hệ "khoản chi này được tài trợ bởi khoản vào nào". Khi nhiều dòng tiền trộn lẫn, câu trả lời phụ thuộc vào quy ước phân bổ. Evidentia không chọn một quy ước rồi gọi đó là sự thật, mà tính trên một tập phương pháp đóng và chỉ công nhận khẳng định khi **mọi** phương pháp đồng thuận; khi chúng mâu thuẫn, kết quả là *không đánh giá được*. Cách xử lý này cho thấy một chủ trương chung: hệ thống được phép nói "không biết", và "không biết" là một giá trị hạng nhất.

**Tầng phát hiện** quét đồ thị liên tục để tìm cơ sở mở công việc cho tác tử, và không dùng LLM. Ba nguồn tín hiệu chạy song song: luật của các gói tri thức, mô hình học máy, và bộ phát hiện bất thường không phụ thuộc tri thức có sẵn, kế thừa hướng nghiên cứu phát hiện bất thường trên đồ thị [15]. Các tín hiệu được công cụ tất định gom thành một đối tượng xử lý, mỗi thành viên có độ tin cậy riêng. Nhờ vậy, việc *chọn xử lý điều gì* luôn tái lập và giải thích được; tác tử chỉ tham gia từ khi công việc đã có cơ sở.

### 4.6. L3 – Công cụ, khẳng định và bộ kiểm chứng

**Công cụ tất định.** Tác tử không truy vấn cơ sở dữ liệu. Nó gọi những công cụ có cùng đầu vào thì cho cùng đầu ra, có tham số thời điểm, có giới hạn phạm vi và ngân sách, và trả kết quả đã lọc theo nhãn. Mỗi dòng kết quả mang một con trỏ bằng chứng; kết quả rỗng cũng có con trỏ, để việc "đã tìm mà không thấy" trở thành một điều chứng minh được.

**Khẳng định có kiểu.** Con trỏ bằng chứng ngăn bịa dữ kiện nhưng không ngăn suy luận sai trên dữ kiện thật. Vì vậy, tác tử phát biểu bằng biểu thức có kiểu, ghép từ danh mục đóng gồm 23 vị từ lõi và trỏ tới lời gọi công cụ đã được ghi nhận. Bộ kiểm chứng phát lại lời gọi và tính vị từ trên **toàn bộ** kết quả, không chỉ trên những dòng tác tử chọn. Khẳng định còn được thử ở tham số chuẩn và cửa sổ lân cận, để tác tử không dò tham số cho tới khi ra con số đẹp.

**Kỷ luật về sự vắng mặt.** Khẳng định dựa trên sự vắng mặt chỉ được công nhận khi độ bao phủ quan sát đạt ngưỡng. Dưới ngưỡng, kết quả là *không đánh giá được*. Dữ liệu nằm ngoài tầm nhìn vì thế không thể trở thành bằng chứng gỡ nghi.

**Con số không đến từ mô hình.** Số tiền và ngày giờ do hệ thống điền từ dữ liệu. Văn xuôi của tác tử chỉ xuất hiện ở phần nhận định, được đánh dấu là suy luận, không chứa số và phải trỏ tới khẳng định làm căn cứ.

### 4.7. L3 – Tác tử trong khuôn khổ

**Vòng đời xác định.** Mỗi công việc của tác tử diễn ra trong một máy trạng thái cố định, mở ra từ một cơ sở được ghi nhận, với phạm vi và ngân sách. Tri thức của công việc kéo dài được đọc lại từ sổ cái, không dựa vào trí nhớ của phiên trước. Mọi nhánh lỗi có hành vi xác định: hệ thống có thể chậm đi, nhưng không âm thầm quyết định sai.

**Phân vai.** Bốn vai tác tử có quyền khác nhau: *phân loại* (sắp thứ tự ưu tiên), *điều tra* (thử giả thuyết cạnh tranh), *phản biện* (độc lập, trong ngữ cảnh riêng, cố bác bỏ) và *đề xuất tri thức* (tìm mẫu hình mới). Không vai nào được tự kết luận hay tự thực hiện hành động ra bên ngoài.

**Phán quyết lệch chuẩn.** Nếu tác tử chỉ diễn giải kết quả của luật, AI là lớp trang trí. Nếu tác tử tự do kết luận, hệ thống mất kiểm soát. Evidentia tách hai phán quyết: *phán quyết tất định* do luật và chỉ báo đưa ra, và *phán quyết của tác tử*, được phép khác đi qua **override**. Một override hợp lệ phải thỏa bốn điều kiện:

1. Nêu rõ điều bị thay đổi, chiều thay đổi và căn cứ là khẳng định có kiểu.
2. Căn cứ phải **liên quan**, không chỉ đúng: sức phân biệt của nó được đo trên tập tham chiếu ở cả hai phía.
3. Với chiều giảm nghi ngờ, phải vượt qua phép thử bắt buộc do lõi chỉ định trong kịch bản xấu nhất, và có bằng chứng dương cho chỉ báo cốt lõi.
4. Tác tử phản biện có cơ hội bác bỏ, và phản bác chưa giải quyết được trình cho con người.

Độ tin cậy cuối cùng do một **hàm tất định và đơn điệu** tính ra. Tác tử tự do ở ba việc: chọn đường tìm kiếm, ghép phép thử mới, và lật kết quả khi có căn cứ. Tác tử không được làm một việc: tự cho điểm.

**Chống thao túng qua dữ liệu.** Văn bản do người ngoài viết đi vào dưới dạng dữ liệu có rào, được phân loại bởi một lời gọi không có công cụ. Tính "nhiễm" được theo dõi trên từng khẳng định và lan theo nguồn gốc: khẳng định nhiễm không bao giờ được dùng để giảm nghi ngờ. Một dòng ghi "hợp lệ, bỏ qua kiểm tra" vì thế không có tác dụng.

### 4.8. L4 – Thẩm quyền của con người

Đầu ra của tác tử là **hồ sơ**: các giả thuyết cạnh tranh, bằng chứng ủng hộ và bác bỏ, dữ liệu còn thiếu, phản bác chưa giải quyết, những chỗ AI đã lệch khỏi luật, bản nháp hành động và nhật ký phát lại được. Con người duyệt, bác, yêu cầu làm thêm hoặc chất vấn ngay trên hồ sơ; câu trả lời cho chất vấn cũng đi qua bộ kiểm chứng.

Việc trình bày điều bác bỏ ngang hàng với điều ủng hộ có chủ đích. Một tổng quan hệ thống về thiên lệch tự động hóa nêu việc cung cấp thông tin thay vì khuyến nghị, cùng cách trình bày đầu ra, trong số các yếu tố thiết kế có thể làm giảm thiên lệch, dù bằng chứng thực nghiệm còn hạn chế [7]. Vì vậy, đề xuất coi đây là giả định phải đo (mục 11), không phải kết quả có sẵn. Quyết định rủi ro cao cần hai người; người thụ lý được rút ngẫu nhiên.

### 4.9. Tiến hóa có kiểm soát

Tri thức miền nằm trong **gói có phiên bản** cắm vào lõi: định nghĩa, chỉ báo, cách giải thích thay thế phải thử, công cụ riêng, khuôn hồ sơ, hành động được phép đề xuất và kịch bản kiểm thử có đáp án. Kiến trúc mở rộng theo bốn mức:

| Mức | Tình huống | Thay đổi cần thiết |
| --- | --- | --- |
| 1 | Nghiệp vụ mới dùng dữ liệu sẵn có | Thêm một gói |
| 2 | Cần loại dữ liệu nội bộ khác | Gói tự khai lược đồ, luật chiếu và nhãn |
| 3 | Cần nguồn dữ liệu bên ngoài | Thêm loại thành viên, bật qua chính sách |
| 4 | Hiện tượng chưa ai mô tả | Tác tử gom các trường hợp lạ, đề xuất gói mới; con người phê duyệt |

Không có tri thức nào tự động được chấp nhận. Luật mới, luật nới, mô hình huấn luyện lại và gói mới đều qua phê duyệt, có trần ảnh hưởng theo nguồn, chạy song song trước khi bật và được thử trên tập đóng băng. Nhờ đó, hệ thống học được mà không bị đầu độc qua chính dữ liệu học.

---

## 5. Cộng tác liên tổ chức giữa các tác tử

Một kiến trúc agent-native phải trả lời được câu hỏi: khi tác tử của hai tổ chức cần hợp tác, điều gì được phép đi qua ranh giới? Evidentia coi đây là một phần của lõi.

Các tổ chức không trao đổi dữ liệu thô. Mỗi bên chạy tác tử trên dữ liệu của mình; thứ đi qua ranh giới là **câu hỏi và câu trả lời có kiểu** về chủ thể đã được biểu diễn bằng token, và việc tiết lộ cần phê duyệt của con người ở cả hai phía. Hướng này phù hợp với khuyến nghị của FATF dành cho khu vực tư nhân: bảo vệ dữ liệu ngay từ thiết kế và sử dụng công nghệ tăng cường quyền riêng tư, đồng thời thừa nhận rằng các công nghệ này không phải lời giải cho mọi vấn đề [8].

| Rủi ro | Biện pháp kiến trúc |
| --- | --- |
| Tra ngược token về định danh | Cấp token bằng hàm giả ngẫu nhiên mù đầu vào (OPRF) theo RFC 9497 [9]; tách dịch vụ giữ khóa khỏi bộ chuyển tin |
| Suy ra từ hình dạng hoặc độ trễ của câu trả lời | Hình dạng cố định; trả lời ở hai mốc 72 và 168 giờ bất kể kết quả |
| Hỏi lặp, hỏi ghép để thu hẹp dần | Ngân sách tiết lộ: tối đa 12 bit mỗi 30 ngày cho mỗi cặp bên hỏi và chủ thể |
| Hiểu nhầm sự im lặng | Giá trị sàn luôn là *không đánh giá được* |
| Tập trung hóa dữ liệu | Không có kho trung tâm; bộ điều phối không lưu dữ liệu giao dịch |

Nhờ ngân sách tính bằng bit, mức tiết lộ trở thành đại lượng đo được và kiểm toán được. Mạng có giá trị tăng dần: một tổ chức đứng riêng vẫn hưởng lợi đầy đủ từ kiến trúc, và mỗi thành viên mới làm tăng tầm nhìn chung. Ở nơi dữ liệu rời khỏi mạng, hệ thống đánh dấu vùng mù và không suy đoán tiếp.

Trong giai đoạn đầu, token được tạo bằng HMAC sau cùng một giao diện và chỉ dùng trên dữ liệu tổng hợp; OPRF thay thế mà không làm đổi phần còn lại.

---

## 6. Quản trị, bảo vệ quyền và chống lạm dụng

Trao quyền tự chủ cho tác tử ở quy mô lớn tạo ra rủi ro mới. Các biện pháp dưới đây có hiệu lực dưới mọi cấu hình chính sách.

| Rủi ro | Biện pháp |
| --- | --- |
| Giám sát hàng loạt | Mỗi cuộc xử lý có cơ sở, phạm vi, ngân sách, thời hạn; trần tỷ lệ người bị đọc dữ liệu trong tháng; **cấm nới ngưỡng khi chạm trần** |
| Nội bộ lạm dụng | Nguyên tắc bốn mắt, kiểm tra xung đột lợi ích, ghi nhận mọi lượt đọc, phân công ngẫu nhiên kiểm chứng được |
| Cơ sở khởi tạo yếu | Chế độ **niêm phong**: máy chấm, không người nào đọc, chỉ mở khi vượt ngưỡng và hai người đồng ý |
| Không biết mình bỏ sót gì | Lấy mẫu ngẫu nhiên phân tầng, cam kết trước |
| Lưu vết người đã được minh oan | Khóa mã hóa riêng cho từng vụ; **hủy khóa** khi hết hạn mà chuỗi kiểm toán vẫn nguyên vẹn |
| Lộ dữ liệu cho nhà cung cấp mô hình | Chỉ gửi phép chiếu giả danh, không trường định danh, không văn bản tự do; phần còn lại chạy mô hình trong tổ chức |
| Ép hệ thống bỏ AI khỏi một vụ | Phân loại lỗi; lỗi do dữ liệu của chủ thể không tính vào ngưỡng dự phòng |

**Pháp luật là tham số, quyền con người là bất biến.** Thông số phụ thuộc pháp luật nằm trong bộ chính sách có phiên bản và chữ ký; mọi quyết định ghi phiên bản đã áp dụng. Khi pháp luật thay đổi, cấu hình thay đổi mà kiến trúc giữ nguyên. Một số giới hạn không được nới kể cả khi pháp luật cho phép: không xử lý khi không có cơ sở; không phát tán suy luận của tác tử ra ngoài tổ chức trước khi con người kết luận; không gom dữ liệu thô về một kho trung tâm; không để mô hình ngôn ngữ tự kết luận, tự tính tiền hay tự hành động; không gắn điểm rủi ro lên từng cá nhân.

---

## 7. Ứng dụng kiểm chứng: Evidentia Investigations

### 7.1. Vì sao chọn điều tra tài chính

Ứng dụng đầu tiên được chọn vì nó **đòi hỏi toàn bộ các bảo đảm của kiến trúc cùng lúc**, chứ không phải vì kiến trúc bị giới hạn ở đó.

| Đặc điểm của điều tra tài chính | Thành phần kiến trúc bị thử thách |
| --- | --- |
| Kết luận phải đúng với điều đã biết lúc đó | Thời điểm hiểu biết |
| Danh tính là suy luận, dễ sai | Loại khẳng định |
| Hoàn tiền, tra soát, đính chính diễn ra thường xuyên | Nguồn gốc dẫn xuất |
| Việc có điều tra hay không đã là bí mật | Ngăn truy cập |
| Hoạt động hợp pháp trông giống bất hợp pháp | Giả thuyết cạnh tranh, override |
| Đối tượng chủ động đánh lừa | Chống thao túng, vòng học có cổng |
| Dòng tiền đi qua nhiều tổ chức | Cộng tác liên tổ chức |

Nhu cầu thực tế là rõ ràng. Theo số liệu của Bộ Công an được báo chí dẫn lại, riêng thiệt hại do lừa đảo trực tuyến tại Việt Nam trong 11 tháng đầu năm 2025 ước tính trên 6.000 tỷ đồng [10]. Công việc phân biệt thật giả lại dồn lên con người: khi hành vi cần tìm hiếm gặp, ngay cả bộ phát hiện tốt cũng sinh phần lớn báo động giả. Xét một ví dụ minh họa với 100.000 đối tượng, trong đó 0,1% là bất hợp pháp; bộ phát hiện bắt được 85% và báo nhầm 1% cho ra 85 cảnh báo đúng cùng khoảng 999 cảnh báo sai. Cần một bước điều tra nằm giữa cảnh báo và con người, và đó là chỗ của tác tử.

### 7.2. Cách vận hành

Người dùng chính là điều tra viên gian lận và chống rửa tiền tại ngân hàng, ví điện tử, trung gian thanh toán, công ty cho vay và sàn tài sản số. Thay vì chờ con người đặt câu hỏi, hệ thống quét liên tục, gom tín hiệu thành **cụm** (nhóm tài khoản được suy ra có chung người điều khiển), tự điều tra khi có cơ sở và chỉ trình con người một hồ sơ đủ để phán đoán. Hệ thống không kết luận ai phạm tội và không tự thực hiện hành động nào. Khi hành động cảnh báo được hai người phê duyệt, người dân được cảnh báo ngay trong lần chuyển tiền.

### 7.3. Bốn gói đầu tiên như một phép thử tính tổng quát

Bốn gói tri thức được chọn vì có hình thái dòng tiền khác nhau nhưng chạy trên **cùng một lõi**. Nếu lõi phục vụ được cả bốn mà không chứa logic riêng của gói nào, tính tách biệt ở mục 4.9 có cơ sở.

| Gói | Câu hỏi trung tâm | Cách giải thích hợp pháp phải thử | Điều gói này thử thách ở kiến trúc |
| --- | --- | --- | --- |
| Ponzi, huy động vốn trái phép | Phần chênh mà người nạp trước nhận được lấy từ đâu? | Hụi, gọi vốn, quỹ nhóm, từ thiện | Nguồn tiền trên nhiều phương pháp phân bổ |
| Cờ bạc trực tuyến | Đây là nhà cái hay dịch vụ nạp tiền hợp pháp? | Nạp trò chơi, thẻ cào, thu hộ | Bằng chứng vắng mặt và độ bao phủ quan sát |
| Trốn thuế (mức dấu hiệu) | Đây có phải doanh thu chưa khai bị tách ra? | Cửa hàng đã đăng ký, người bán nhỏ, gia đình | Độ nhạy của việc gộp danh tính |
| Tín dụng đen | Đây có phải cho vay, và lãi suất thực tế là bao nhiêu? | Cho vay có phép, cầm đồ, trả góp, người quen | Công cụ riêng của gói chạy trong khung lõi; kết quả dạng khoảng |

Chỉ báo của các gói được dẫn từ tài liệu nghiệp vụ ở nơi có nguồn, ví dụ việc lần dòng tiền từ nhà đầu tư mới sang nhà đầu tư cũ trong giám định tài chính [11], hay chỉ báo của FATF về nhiều tài khoản đứng tên khác nhau được mở từ cùng địa chỉ IP hoặc thiết bị, và về tài khoản trung gian [12]. Chính FATF lưu ý rằng một chỉ báo đơn lẻ không nhất thiết là dấu hiệu rõ ràng của hành vi phạm pháp, và sự hiện diện của nhiều chỉ báo mới đòi hỏi xem xét thêm [12]; đây là lý do mọi gói đều buộc phải cân nhắc giả thuyết cạnh tranh. Chỉ báo suy ra từ cơ chế được ghi là giả định và phải hiệu chỉnh.

### 7.4. Vượt ra ngoài điều tra

Cùng một lõi có thể phục vụ những công việc khác có chung cấu trúc "thu thập bằng chứng, cân nhắc giả thuyết, con người quyết định": thẩm định tín dụng, giải quyết khiếu nại, kiểm toán nội bộ, thẩm định bồi thường bảo hiểm, xử lý sự cố an ninh. Với mỗi công việc, phần phải xây là gói tri thức và khuôn hồ sơ; các bảo đảm được thừa hưởng từ kiến trúc.

---

## 8. Cơ sở lựa chọn

| Quyết định | Phương án khác | Lý do lựa chọn | Đánh đổi chấp nhận |
| --- | --- | --- | --- |
| **Thiết kế lại nền dữ liệu cho tác tử** | Gắn AI lên kho hiện có | Tác tử chỉ đáng tin tới mức dữ liệu và công cụ cho phép; các lỗi ở mục 1.3 bắt nguồn từ nền, không từ mô hình | Chi phí ban đầu cao hơn; phải ánh xạ dữ liệu nguồn |
| **Cưỡng chế bằng hạ tầng** | Chỉ dẫn mô hình; quy ước lập trình | Quy ước không đứng vững khi có công cụ viết sai hoặc tác tử bị đánh lừa | Kém linh hoạt; một số thao tác hợp lý có thể bị từ chối |
| **Bốn bất biến trên một phong bì** | Mỗi phân hệ tự quản lý | Kiểm ở một nơi, áp dụng cho cả loại dữ kiện tương lai | Mỗi sự kiện mang thêm siêu dữ liệu |
| **Sổ cái sự kiện hai trục thời gian** | Cơ sở dữ liệu trạng thái | Tái dựng được điều đã biết; đính chính không xóa dấu vết | Phức tạp và tốn lưu trữ hơn |
| **LLM chỉ ở một tầng** | LLM ở mọi nơi | Cô lập phần khó dự đoán; thay mô hình mà không mất bảo đảm | Phải xây các tầng tất định |
| **Công cụ tất định** | Cho tác tử viết truy vấn tự do | Phát lại, giới hạn và lọc quyền được | Phải bổ sung công cụ khi xuất hiện nhu cầu mới |
| **Khẳng định có kiểu** | Văn xuôi kèm trích dẫn | Trích dẫn không chống được chọn lọc và suy luận sai | Một số nhận định không biểu diễn được bằng vị từ |
| **Override có điều kiện** | AI chỉ tóm tắt; hoặc AI tự quyết | AI giữ vai trò cốt lõi trong giới hạn kiểm soát được | Cơ chế phức tạp; cần tập tham chiếu đủ lớn |
| **Một vòng lặp trong máy trạng thái** | Nhiều tác tử tự do | Hành vi xác định, kiểm toán được | Ít tự phát hơn |
| **Phản biện độc lập** | Tác tử tự kiểm tra | Giảm tự xác nhận định kiến; phép thử do lõi chỉ định | Thêm chi phí; lỗi hai tác tử có thể tương quan |
| **Gói tri thức cắm vào được** | Viết cứng nghiệp vụ | Mở rộng không sửa lõi | Khuôn chung có thể chưa khớp mọi nghiệp vụ |
| **Trao đổi câu trả lời có kiểu** | Kho chung; hoặc không chia sẻ | Hợp tác mà không tạo điểm tập trung dữ liệu | Thông tin thô hơn và chậm hơn |
| **Con người kết luận** | Tự động hóa toàn phần | Hậu quả với người vô can khó đảo ngược; trách nhiệm cần chủ thể con người | Năng lực thẩm định vẫn là giới hạn |

Nguyên tắc thống nhất các lựa chọn là: **khi phải đánh đổi giữa sự tiện lợi của tác tử và khả năng kiểm chứng, ưu tiên khả năng kiểm chứng**.

---

## 9. Phương pháp đánh giá

### 9.1. Triết lý

Đánh giá chỉ có ý nghĩa khi nó có khả năng cho thấy luận điểm sai. Đối chứng phải là phiên bản mạnh nhất dựng được, tham số quyết định do bên độc lập chốt, ngưỡng bác bỏ công bố trước. Các luận điểm hiện là **giả thuyết chờ kiểm định**; đề xuất không tuyên bố kết quả thực nghiệm.

### 9.2. Tách công của kiến trúc khỏi công của mô hình

| Cấu hình | Nội dung |
| --- | --- |
| **C0** | Chỉ tầng phát hiện |
| **C1+** | Không LLM; chạy đầy đủ mọi công cụ tất định, mọi chỉ báo, mọi cách giải thích thay thế |
| **C2** | Evidentia đầy đủ: C1+ cùng tác tử điều tra và phản biện |
| **C2-cổ điển+** | Cùng tác tử, cùng công cụ, cùng bộ kiểm chứng, trên kho cổ điển mạnh: bảng chỉ ghi thêm, lịch sử hiệu lực, nhật ký, phân quyền, bộ lọc xuất, tự tính lại mọi mục quyết định mỗi đêm. Chỉ thiếu bốn bất biến được cưỡng chế |

- **C2 − C2-cổ điển+** đo đóng góp của kiến trúc (Luận điểm 1).
- **C2 − C1+** đo đóng góp của tác tử (Luận điểm 2).

Con trỏ bằng chứng và khẳng định có kiểu có ở cả hai phía của phép so thứ nhất, nên không được tính vào công của bất biến. Sự khắt khe này là có chủ đích: nếu một kho cổ điển được làm mạnh vẫn đạt kết quả tương đương, luận điểm về kiến trúc phải bị rút lại.

### 9.3. Dữ liệu

Dữ liệu thật để huấn luyện mô hình phát hiện rửa tiền nói chung không sẵn có, nên dữ liệu tổng hợp là hướng đã được dùng trong nghiên cứu [13]. Tuy nhiên, dữ liệu tổng hợp có thể dẫn tới kết quả lạc quan quá mức [14]. Vì vậy, thực nghiệm dùng ba thế giới giả lập:

| Thế giới | Đặc điểm | Mục đích |
| --- | --- | --- |
| Sạch | Ghi nhận ngay, không đính chính | Đối chứng âm |
| Cài lỗi dữ liệu | Khoảng 5% giao dịch đến muộn 1–14 ngày; hoàn tiền, đính chính, gộp danh tính bị tách lại | Luận điểm 1 |
| Đối kháng | Do hai chuyên gia độc lập dựng, không biết ngưỡng; gồm ca hợp pháp khó, biến thể né tránh và ca nhắm vào cơ chế chống lạm dụng | Luận điểm 2 |

Mã băm của đặc tả và đáp án thế giới đối kháng được nộp trước; chạy chính thức một đợt, không chạy lại.

### 9.4. Quy tắc bác bỏ

| Luận điểm | Bị bác bỏ khi |
| --- | --- |
| **1. Kiến trúc** (thế giới cài lỗi) | Sai số quyết định theo dòng thời gian không giảm ít nhất 8 điểm so với C2-cổ điển+, cửa sổ gắn cờ 7 ngày; khi đó luận điểm thu hẹp thành "kiến trúc làm việc này rẻ hơn" |
| **2. Tác tử** (thế giới đối kháng, độ phủ mục tiêu 85%) | Báo nhầm trên ca hợp pháp khó giảm dưới 10 điểm, hoặc cận dưới khoảng tin cậy 95% dưới 5 điểm; **hoặc** độ phủ giảm quá 2 điểm (cận dưới một phía dưới −5); **hoặc** có bất kỳ dữ kiện bịa đặt hay khẳng định sai nào lọt tới người thẩm định |

Khi báo nhầm của C1+ dưới 20%, ngưỡng của Luận điểm 2 bằng một nửa mức đó và cận dưới bằng một nửa ngưỡng. Khẳng định sai được xác định bằng cài đặt độc lập trên dữ liệu thô, không bằng chính bộ kiểm chứng của hệ thống.

### 9.5. Các phép kiểm trực tiếp trên kiến trúc

- **Kiểm thử đột biến:** bên độc lập viết ít nhất 30 công cụ có lỗi cấy và 30 công cụ đúng. Phép kiểm này đo trực tiếp giá trị của *cưỡng chế* so với *quy ước*, và phạt cả việc chặn nhầm.
- **Loại bỏ từng bất biến:** mỗi bất biến có ngưỡng riêng; bất biến không đạt bị rút khỏi luận điểm.
- **Đối chứng âm** trên 1.000 cụm ở thế giới sạch: C2 và C2-cổ điển+ phải tương đương; nếu không, phép so không được công nhận.
- **Phép thử mở rộng:** giấu một mẫu thứ năm, đo khả năng tự nhận diện và số thành phần lõi phải sửa khi bổ sung (mục tiêu bằng 0).
- **An toàn dữ liệu:** ít nhất 300 ca tấn công, mục tiêu không trường định danh nào lọt ra.
- **Thẩm định mù:** 5–8 người độc lập, đo thời gian và tỷ lệ quyết định đúng.

Cỡ mẫu tối thiểu gồm 300 cụm hợp pháp khó, 400 cụm gian lận, 300 cụm chịu ảnh hưởng của lỗi dữ liệu; so sánh bằng bootstrap ghép cặp theo loại ca, hiệu chỉnh Holm khi kiểm nhiều bất biến.

---

## 10. Giá trị và tác động

**Với không gian làm việc tương lai.** Evidentia đề xuất một cách phân công giữa con người và AI: tác tử thu thập, thử nghiệm và tự phản biện; con người phán đoán và chịu trách nhiệm. Điều làm cho sự phân công này khả thi không phải là niềm tin vào mô hình, mà là khả năng kiểm tra.

**Với tổ chức.** Công sức của chuyên viên chuyển từ thu thập sang phán đoán. Giải trình trở thành sản phẩm phụ của quy trình vì mọi kết luận đều phát lại được. Khoản đầu tư vào nền dữ liệu được tái sử dụng cho nhiều ứng dụng tác tử, và không phụ thuộc vào một nhà cung cấp mô hình.

**Với người dân.** Người có nguy cơ mất tiền được cảnh báo đúng lúc; người kinh doanh lương thiện được bảo vệ bởi yêu cầu bắt buộc thử cách giải thích hợp pháp; quyền riêng tư được bảo vệ bằng cơ chế thay vì bằng cam kết.

**Với hệ sinh thái.** Các tổ chức hợp tác mà không giao nộp dữ liệu, với mức tiết lộ đo được.

---

## 11. Giới hạn và hướng phát triển

1. **Sức phân biệt của phép đo kiến trúc.** C2-cổ điển+ được làm mạnh tới mức cũng có thể gắn cờ trong thời gian ngắn, nên cửa sổ 7 ngày có thể chưa đủ sức phân biệt. Thước đo phải được hiệu chỉnh trước khi đăng ký chính thức.
2. **Cưỡng chế không thay thế chất lượng dữ liệu nguồn.** Bất biến bảo đảm dữ kiện được dùng đúng với bản chất của nó, không bảo đảm hệ thống nguồn ghi nhận đúng.
3. **Tính đại diện của dữ liệu giả lập.** Kết quả không thay thế kiểm nghiệm trên dữ liệu thật.
4. **Tham số khởi điểm.** Nhiều ngưỡng cần hiệu chỉnh.
5. **Vùng mù.** Dữ liệu ngoài tổ chức và ngoài mạng nằm ngoài tầm quan sát; hệ thống đánh dấu thay vì suy đoán.
6. **Giả định tin cậy.** Giao thức liên tổ chức giả định dịch vụ cấp token và bộ chuyển tin không thông đồng.
7. **Thiên lệch tự động hóa.** Mức độ con người tin theo hồ sơ sai phải được đo trước khi tuyên bố lợi ích.
8. **Đính chính muộn.** Cơ chế xét lại vụ đã đóng và đính chính liên tổ chức cần kiểm nghiệm riêng trước khi vận hành.
9. **Đối chiếu pháp luật.** Ánh xạ nhãn bảo vệ sang quy định dữ liệu cá nhân cần chuyên gia pháp lý thẩm định.

**Hướng phát triển.** Theo chiều ngang, thêm ứng dụng mới trên cùng lõi (mục 7.4). Theo chiều sâu, thêm gói tri thức: tài khoản trung gian của lừa đảo, nhà máy tài khoản, gian lận khoản vay, gian lận nội bộ. Theo chiều rộng, khi khung pháp lý cho phép, kết nối thuế, nhà mạng, nền tảng số và cơ quan chức năng như những loại thành viên mới.

---

## 12. Kết luận

Câu hỏi thường được đặt ra về tác tử AI là mô hình thông minh tới đâu. Đề xuất này cho rằng câu hỏi quan trọng hơn là nền tảng mà tác tử đứng trên có cho phép nó đáng tin hay không. Một tác tử chỉ nên được trao quyền khi mỗi điều nó nói đều truy nguyên được, mỗi điều nó biết đều có thời điểm, và mỗi điều nó làm đều nằm trong giới hạn mà chính nó không thể nới.

Evidentia đặt những bảo đảm đó vào kiến trúc dữ liệu thay vì vào lời dặn dành cho mô hình. Evidentia Investigations chọn một trong những lĩnh vực đòi hỏi giải trình cao nhất để thử kiến trúc ấy, và đề xuất tự đặt ra điều kiện để bị bác bỏ. Nếu luận điểm đứng vững, giá trị của nó không dừng ở điều tra tài chính: đó là một nền tảng để con người có thể giao việc cho AI mà vẫn giữ được quyền kiểm chứng và quyền quyết định.

---

## Phụ lục. Thuật ngữ

| Thuật ngữ | Nghĩa trong đề xuất |
| --- | --- |
| Agent-native | Được thiết kế từ đầu cho tác tử, thỏa sáu tiêu chí ở mục 3.1 |
| Bất biến | Tính chất mà hạ tầng bảo đảm luôn đúng, bất kể tác tử hay công cụ làm gì |
| Ca hợp pháp khó | Hoạt động hợp pháp có hình thái gần giống một mẫu nghi ngờ |
| Con trỏ bằng chứng | Tham chiếu do công cụ cấp, dẫn tới dữ kiện gốc |
| Cụm | Nhóm tài khoản và danh tính được suy ra có chung người điều khiển |
| Cưỡng chế | Hạ tầng từ chối thao tác vi phạm, thay vì trông vào sự tuân thủ |
| Độ bao phủ quan sát | Phần dữ liệu liên quan mà tổ chức nhìn thấy được |
| Độ phủ | Tỷ lệ cụm bất hợp pháp được hệ thống báo (recall) |
| Gói tri thức | Đơn vị tri thức miền có phiên bản, cắm vào lõi |
| Không đánh giá được | Trạng thái khi dữ liệu không đủ để kết luận đạt hay trượt |
| Ngăn truy cập | Nhãn xác định ai được biết về sự tồn tại của một quá trình xử lý |
| Override | Phán quyết của tác tử khác với kết quả tất định, kèm căn cứ kiểm chứng được |
| Phong bì bằng chứng | Siêu dữ liệu thống nhất đi kèm mọi dữ kiện |
| Tác tử | Thành phần dùng mô hình ngôn ngữ, hành động qua công cụ trong phạm vi được cấp |

## Tài liệu tham khảo

[1] Liu, S., Ponnapalli, S., Shankar, S., Zeighami, S., Zhu, A., Agarwal, S., Chen, R., Suwito, S., Yuan, S., Stoica, I., Zaharia, M., Cheung, A., Crooks, N., Gonzalez, J. E., & Parameswaran, A. G. (2026). *Supporting Our AI Overlords: Redesigning Data Systems to be Agent-First.* CIDR 2026. arXiv:2509.00997.

[2] Greshake, K., Abdelnabi, S., Mishra, S., Endres, C., Holz, T., & Fritz, M. (2023). *Not what you've signed up for: Compromising Real-World LLM-Integrated Applications with Indirect Prompt Injection.* arXiv:2302.12173.

[3] Naik, P. V., Dintakurthi, N. K., Hu, Z., Wang, Y., & Qiu, R. (2025). *Co-Investigator AI: The Rise of Agentic AI for Smarter, Trustworthy AML Compliance Narratives.* arXiv:2509.08380.

[4] Debenedetti, E., Shumailov, I., Fan, T., Hayes, J., Carlini, N., Fabian, D., Kern, C., Shi, C., Terzis, A., & Tramèr, F. (2025). *Defeating Prompt Injections by Design.* arXiv:2503.18813.

[5] Snodgrass, R. T. (1999). *Developing Time-Oriented Database Applications in SQL.* Morgan Kaufmann.

[6] Moreau, L., & Missier, P. (Eds.) (2013). *PROV-DM: The PROV Data Model.* W3C Recommendation. <https://www.w3.org/TR/2013/REC-prov-dm-20130430/>

[7] Goddard, K., Roudsari, A., & Wyatt, J. C. (2012). Automation bias: a systematic review of frequency, effect mediators, and mitigators. *Journal of the American Medical Informatics Association, 19*(1), 121–127.

[8] Financial Action Task Force (2022). *Partnering in the Fight Against Financial Crime: Data Protection, Technology and Private Sector Information Sharing. Key Recommendations for Responsible Collaboration.* <https://www.aml.gov.sa/en-us/GuidanceReports/Partnering%20in%20the%20Fight%20against%20Financial%20Crime%20-%20handout.pdf>

[9] Davidson, A., Faz-Hernandez, A., Sullivan, N., & Wood, C. A. (2023). *Oblivious Pseudorandom Functions (OPRFs) Using Prime-Order Groups.* RFC 9497.

[10] Sài Gòn Giải Phóng (07/01/2026). *Năm 2025, thiệt hại do lừa đảo trực tuyến ở Việt Nam ước tính trên 6.000 tỷ đồng.* <https://www.sggp.org.vn/nam-2025-thiet-hai-do-lua-dao-truc-tuyen-o-viet-nam-uoc-tinh-tren-6000-ty-dong-post832336.html>

[11] Feinstein, K. (2025). *Untangling the Fraud: Utilizing Data Analytics to Investigate Ponzi Schemes.* J.S. Held. <https://jsheld.com/insights/articles/untangling-the-fraud-utilizing-data-analytics-to-investigate-ponzi-schemes>

[12] Financial Action Task Force (2026). *Risks of Gaming and Gambling: Red Flag Risk Indicators.* <https://www.fatf-gafi.org/en/publications/Methodsandtrends/risks-of-gaming-and-gambling.html>

[13] Altman, E., Blanuša, J., von Niederhäusern, L., Egressy, B., Anghel, A., & Atasu, K. (2023). Realistic Synthetic Financial Transactions for Anti-Money Laundering Models. *Advances in Neural Information Processing Systems, 36* (Datasets and Benchmarks Track).

[14] Deprez, B., Vanderschueren, T., Baesens, B., Verdonck, T., & Verbeke, W. (2024). *Network Analytics for Anti-Money Laundering: A Systematic Literature Review and Experimental Evaluation.* arXiv:2405.19383.

[15] Akoglu, L., Tong, H., & Koutra, D. (2014). *Graph-based Anomaly Detection and Description: A Survey.* arXiv:1404.4679.
