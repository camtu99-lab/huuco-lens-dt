# Lớp học trong MolSnap: đăng nhập, giao bài, xem kết quả

## Giáo viên (một lần)
0. **Chưa có mã giáo viên?** Thanh bên > **Đăng nhập / Tham gia lớp** > **Giáo viên** > chọn **Chưa có mã, tạo mã**: nhập họ tên, tự đặt mã (6-24 ký tự) hoặc bấm **Tạo mã ngẫu nhiên**, rồi vào luôn với vai trò giáo viên. Lần sau chọn **Đã có mã**. Mã được lưu dạng băm nên quên mã thì phải tạo mã mới. Muốn chỉ người được mời mới tạo được mã, đặt `TEACHER_INVITE` trong Secrets (mã mời); khi đó ô tạo mã sẽ hỏi mã mời. Mã chung `TEACHER_CODE` vẫn dùng được như trước.
1. (Tùy chọn) Đặt `TEACHER_CODE` trong Secrets (và nên nối Google Sheets, xem HUONG_DAN_GOOGLE_SHEETS.md, để dữ liệu không mất).
2. Thanh bên > **Đăng nhập / Tham gia lớp** > chọn **Giáo viên**, nhập mã giáo viên. Sau đó mở tab **Lịch sử tra cứu** (hoặc nút **Quản lý lớp**). Tải lại trang thì phải nhập lại mã (không lưu trong địa chỉ trang).
3. Tab **Lớp & tài khoản**: tạo lớp (mã lớp ví dụ `10A1`). Đưa mã lớp cho học sinh.
4. Tab **Giao bài**: chọn lớp, đặt tên bài, chọn dạng (vẽ công thức / gọi tên / cả hai), chọn chất hoặc để ngẫu nhiên, đặt hạn, bật/tắt gợi ý.
5. Tab **Kết quả bài**: bảng ai làm đúng lần đầu, đúng sau mấy lần, sai, chưa làm; tải CSV.
6. Tab **Chỗ hay sai**: chủ đề và câu cả lớp hay sai nhất, và cả lớp tra cứu nhiều ở tab nào.
7. Quên PIN: tab **Lớp & tài khoản > Đặt lại PIN** (lịch sử và bài nộp vẫn giữ; học sinh đăng ký lại với PIN mới). Đổi PIN thì các địa chỉ đăng nhập cũ hết hiệu lực.

## Học sinh
- Dùng các công cụ Hóa học không cần đăng nhập (khách; lịch sử chỉ lưu trong phiên). Cần đăng nhập để làm bài giáo viên giao và lưu lịch sử, kết quả.
- Thanh bên > **Đăng nhập / Tham gia lớp** > **Học sinh**. Lần đầu chọn **Đăng ký lần đầu** (mã lớp, họ tên, PIN 4-12 ký tự, nhập lại PIN); những lần sau chọn **Đã có tài khoản**. Mỗi tên chỉ có một tài khoản trong lớp.
- Sau khi đăng nhập, thanh bên hiện tên, lớp, trạng thái kết nối, số bài hoàn thành và độ chính xác (tính từ bài nộp thật). Nút **Hồ sơ** cho xem chủ đề hay sai, gợi ý ôn tập và đổi PIN.
- Tab **Luyện tập**: "Tự luyện" hoặc "Bài giáo viên giao". Mỗi câu có 3 gợi ý tăng dần và 3 lần nộp; hết lần mới hiện đáp án.
- Trợ lý AI mặc định ở chế độ gợi ý từng bước (không đưa đáp án ngay); có công tắc để tắt.
- Đăng nhập học sinh được giữ khi tải lại trang (mã ký trong địa chỉ, không chứa PIN). Gửi nguyên địa chỉ cho bạn khác là cho họ dùng tài khoản của mình.

## Chi phí và ổn định (Secrets, đều tùy chọn)
- `MAX_PER_SESSION`: số lượt gọi AI mỗi phiên (mặc định 15).
- `MAX_PER_DAY`: số lượt tra cứu mỗi học sinh có tên mỗi ngày (mặc định 0 = không giới hạn).
- Kết quả AI giống hệt nhau (cùng ảnh/câu hỏi, cùng ngôn ngữ) được nhớ 24 giờ, không tốn thêm lượt gọi.
- `GEMINI_FALLBACK_MODEL`: mô hình dự phòng khi mô hình chính quá tải hoặc hết hạn mức.
- `APP_SECRET`: khóa ký mã đăng nhập (không đặt thì dùng TEACHER_CODE).

## Giới hạn hiện tại
- Chấm tự động áp dụng cho ngân hàng đề có sẵn (khoảng 44 chất: gọi tên và vẽ công thức), chưa có cân bằng phương trình hay đồng phân.
- Chưa có hạn mức theo lớp, chỉ theo phiên và theo học sinh.

## Giao bài kèm tệp (tải lên / tải về)
- **Giáo viên:** tab *Lịch sử tra cứu → Giao bài*, mục "📎 Đính kèm tệp" khi giao bài (tối đa 5 tệp, mỗi tệp 1 MB). Có thể giao bài **chỉ gồm tệp**, không cần chọn chất. Bài đã giao có thể thêm/xóa tệp trong mục "📎 Tệp đính kèm".
- **Học sinh:** tab *Luyện tập → Bài giáo viên giao*: bấm **👁️ Xem** để đọc yêu cầu ngay trên trang (ảnh, PDF, txt, Word) hoặc **⬇️ Tải về**; Excel/PowerPoint chỉ tải về. Học sinh cũng có thể tải tài liệu của giáo viên và nộp tệp bài làm (ảnh, PDF, Word…).
- **Giáo viên xem bài nộp:** tab *Kết quả bài → 📥 Tệp học sinh nộp*, bấm Tải về từng tệp.
- Định dạng nhận: pdf, doc, docx, xls, xlsx, ppt, pptx, txt, csv, png, jpg, jpeg, gif, zip.
- Ảnh png/jpg tới 20 MB được tự nén xuống dưới 1 MB (đổi thành .jpg); các định dạng khác vẫn giới hạn 1 MB.
- Tệp được lưu cùng nơi với bài giao (Google Sheets nếu đã cấu hình, ngược lại thư mục data/tables/), nên giữ tệp nhỏ.

## Phiếu trả lời trực tuyến (trắc nghiệm / đúng-sai / trả lời ngắn)
- **Xem đề:** file Word (.docx) hiện đúng định dạng gốc (đậm/nghiêng, chỉ số trên/dưới, bảng, hình PNG/JPG). Hình dạng EMF/WMF trình duyệt không vẽ được, sẽ hiện khung "tải file Word để xem". Công thức Word (equation) không hiện, nên để học sinh tải file về nếu đề có.
- **Giáo viên:** khi giao bài, đính kèm đề .docx rồi tick "📝 Tạo phiếu trả lời trực tuyến". App tự đoán số câu mỗi phần từ đề (Phần I/II/III), có thể chỉnh. Nhập đáp án: phần I là chuỗi chữ A–D viết liền (dấu - nếu chưa có), phần II nhập Đ/S cho từng ý (vd. ĐSĐS), phần III nhập đáp án (nhiều cách viết chấp nhận cách nhau dấu ;). Bài đã giao có thể tạo/sửa phiếu trong mục "📝 Phiếu trả lời".
- **Học sinh:** xem đề rồi làm phiếu ngay bên dưới: Phần I chọn 1 đáp án, Phần II chọn Đúng/Sai từng ý, Phần III nhập đáp án. Bấm Nộp bài để được chấm tự động, được nộp lại nhiều lần; hệ thống chỉ báo điểm và các câu cần xem lại, không lộ đáp án.
- **Thang điểm (THPT 2025+):** phần I và III mỗi câu 0,25; phần II đúng 1/2/3/4 ý được 0,1/0,25/0,5/1,0. Đề chuẩn 18+4+6 câu = 10 điểm. Câu chưa có đáp án không tính điểm.
- **Kết quả:** tab *Kết quả bài → 📝 Điểm phiếu trả lời*: điểm từng học sinh, người chưa nộp, các câu hay sai.

## Làm bài trực tiếp trên đề
Khi bài giao có đề .docx và phiếu trả lời, học sinh thấy **đề hiện đúng định dạng và các ô trả lời nằm ngay trong đề**: ô chọn A–D dưới mỗi câu phần I, ô Đúng/Sai ngay dưới từng ý a), b), c), d) ở phần II, ô nhập đáp án dưới mỗi câu phần III. Bấm **Nộp bài** ở cuối đề để được chấm.
- App ghép ô vào đề dựa trên chữ "Phần I/II/III" và "Câu N." trong file Word. Nếu đề đánh số câu bằng danh sách tự động của Word (không có chữ "Câu N."), hoặc số câu trong phiếu không khớp đề, app tự dùng phiếu rời: học sinh xem đề ở trên và chọn đáp án ở phiếu bên dưới.

## Đề có kèm đáp án: tự đọc, tự chấm
- **Giáo viên:** đính kèm file đề .docx **có sẵn đáp án** khi giao bài. App tự đọc đáp án từ: bảng/danh sách "ĐÁP ÁN" hoặc "HƯỚNG DẪN CHẤM" ở cuối đề (phần I dạng 1.B 2.A… hoặc bảng, phần II dạng ĐSĐS hoặc a) Đ b) S…, phần III dạng Câu 1: 12,5), dòng "Đáp án: B" dưới từng câu, hoặc đáp án A–D gạch chân/tô màu trong đề. Kết quả đọc được điền sẵn vào phiếu để giáo viên kiểm tra lại trước khi giao. Đáp án đọc sai/thiếu thì sửa tay ngay trong phiếu.
- **File đáp án để riêng:** tải kèm cả file đề và file đáp án (.docx) khi giao bài; file chỉ có đáp án không gửi cho học sinh. Với bài đã giao, vào mục "📝 Phiếu trả lời → Có file đáp án" để tải lên.
- **Bản học sinh không lộ đáp án:** phần đáp án ở cuối file được tự cắt khỏi bản học sinh xem/tải; dòng "Đáp án: …", chữ (Đúng)/(Sai) và dấu in đậm ở đáp án A–D được ẩn khi làm bài trực tuyến. Nếu không cắt được, app cảnh báo; khi đó nên dùng đề sạch và đáp án file riêng.
- **Học sinh:** làm ngay trên đề rồi bấm Nộp bài; app chấm ngay, hiện ✅/❌ từng câu kèm lựa chọn của em và (nếu giáo viên bật "Cho học sinh xem đáp án đúng sau khi nộp") đáp án đúng. Bấm "🔁 Làm lại bài" để làm lại.
- Chỉ đọc được file Word .docx (chưa đọc PDF hay .doc cũ).

## Điền đáp án nhanh bằng file
Ở phiếu trả lời (khi giao bài hoặc sửa bài đã giao) có ô **📄 Tải file đáp án để điền tự động**. Chọn file Word (.docx), PDF có chữ, hoặc .txt (file đề có đáp án hoặc file đáp án riêng), app điền sẵn đáp án cả ba phần; kiểm tra lại rồi giao bài hoặc bấm Lưu phiếu. PDF là ảnh quét thì không đọc được. Đọc PDF cần thư viện `pypdf` (đã thêm vào requirements.txt).

## Đề hiện đầy đủ theo từng phần khi làm bài
Học sinh luôn thấy **nguyên đề** (Phần I, II, III, từng câu hỏi) ngay trong trang làm bài, ô trả lời nằm dưới từng câu. Nếu phiếu có nhiều câu hơn đề (ví dụ nhập nhầm số câu), các câu thừa được xếp riêng ở cuối đề, không làm mất chế độ làm trên đề. Nếu thấy mục "Các câu còn lại trong phiếu", hãy vào "📝 Phiếu trả lời" của bài đó, chỉnh lại số câu từng phần cho khớp với đề rồi bấm Lưu phiếu.

## Thời gian làm bài và bắt buộc làm đủ ô
- **Giáo viên:** khi giao bài (cả Luyện tập và Kiểm tra) đặt **Thời gian làm bài (phút)**; 0 là không giới hạn.
- **Học sinh:** bài có giờ sẽ hiện nút **Bắt đầu làm bài**. Đồng hồ đếm ngược dính ở đầu trang, giờ bắt đầu lưu ở máy chủ nên tải lại trang không làm lại đồng hồ. Hết giờ bài tự nộp (nộp muộn quá 2 phút bị từ chối).
- **Phải làm đủ mọi ô** (phần I, II, III) mới nộp được; thiếu ô nào app báo rõ câu nào. Khi đã hết giờ thì được nộp dù còn thiếu. Việc kiểm tra làm ở cả máy chủ nên không lách được.

## Chia bài thành hoạt động và theo dõi tiến độ
- **Giáo viên:** khi giao bài, mở mục "🧩 Chia bài thành các hoạt động", mỗi dòng là một hoạt động (VD: Hoạt động 1: Xem video). Cột "Hoàn thành khi": học sinh tự bấm xong, tự xong khi nộp phiếu trả lời, hoặc tự xong khi nộp tệp bài làm. Bài đã giao thì sửa ở mục "🧩 Hoạt động".
- **Học sinh:** trong bài thấy danh sách hoạt động, thanh tiến độ (đã xong x/y, %) và hoạt động nào "chưa học"; hoạt động tự bấm thì gạt công tắc "Đã xong".
- **Kết quả (tab Kết quả kiểm tra / luyện tập):** mục "🧩 Tiến độ theo hoạt động" cho % cả lớp đã xong từng hoạt động, danh sách em chưa làm, bảng % của từng học sinh và nút tải CSV.

### Bản nâng cấp: lộ trình hoạt động, tiến độ và thành thạo
- Mỗi hoạt động có: tên, loại, mục tiêu, hướng dẫn, phút, điểm tối đa, trọng số, ngưỡng đạt %, số lần, chủ đề, mức (nhận biết/thông hiểu/vận dụng), bắt buộc, cách hoàn thành. Chọn học tuần tự ở mục "🧩 Hoạt động" của bài.
- **Tiến độ (%)** = tổng trọng số hoạt động bắt buộc đã hoàn thành / tổng trọng số hoạt động bắt buộc x 100 (trọng số bằng nhau thì là tỷ lệ số hoạt động). Mở tài liệu không làm hoạt động hoàn thành.
- **Thành thạo** theo chủ đề = trung bình có trọng số của % điểm các hoạt động đã chấm; trọng số = độ khó (1 / 1,5 / 2) x 0,7^k (k = số kết quả mới hơn). Dưới 2 kết quả đã chấm thì hiện "chưa đủ dữ liệu".
- Trạng thái: chưa bắt đầu, đang thực hiện, chờ giáo viên đánh giá, đã hoàn thành, cần thực hiện lại. Hoạt động "nộp tệp" do giáo viên chấm trong mục "✍️ Chấm bài nộp tệp".
- **Số lần làm** (cột "Số lần") được chặn ở máy chủ cho hoạt động nộp phiếu; học sinh hết lượt thì phải nhờ giáo viên bấm "🔁 Cho học sinh làm lại phiếu" (trong chi tiết học sinh, tab Kết quả).
- **Hạn riêng từng hoạt động** (cột "Hạn"): không điền thì dùng hạn của cả bài. Nộp muộn vẫn được nhận nhưng ghi nhãn "Nộp muộn".
- **Lịch sử làm bài** (thời gian làm, điểm, câu sai, nộp muộn) hiện trong chi tiết từng học sinh. Thời gian làm chỉ có khi bài có đặt giờ làm bài.
- **AI đề xuất hoạt động:** khi giao bài, chọn tệp Word/PDF/txt rồi bấm "🤖 AI đề xuất hoạt động từ tệp đã chọn" trong mục "🧩 Chia bài thành các hoạt động". Kết quả chỉ là bản nháp trong bảng soạn: sửa xong phải tick "Tôi đã xem lại và đồng ý" mới giao được. Câu hỏi AI đề xuất chỉ để tham khảo/tải về, không tự dùng làm đáp án chấm điểm. Mỗi phiên tối đa 5 lần gợi ý.
- **Trắc nghiệm trong app:** chọn "Hoàn thành khi" = "Làm trắc nghiệm trong app (tự chấm)", lưu hoạt động, rồi nhập câu hỏi ở phần "Câu hỏi" của hoạt động đó (để trống A-D = câu trả lời ngắn, nhiều cách viết cách nhau dấu ;). Học sinh làm ngay trong thẻ hoạt động; máy chủ chấm, chặn quá số lần, không lộ đáp án. Câu hỏi AI nháp chỉ thành bài làm khi giáo viên tick "đã kiểm tra đáp án" lúc giao bài.
- **Tài liệu riêng từng hoạt động:** đính kèm tệp cho bài, rồi ở mục "🧩 Hoạt động" chọn tệp thuộc hoạt động nào.
- **AI cho học sinh:** nút "🤖 AI phân tích lỗi và gợi ý ôn tập" chỉ dùng bài làm thật của em; bài luyện thêm do AI tạo chưa được duyệt nên không tính vào tiến độ hay thành thạo.
- **Báo cáo Excel (.xlsx):** 3 sheet (ma trận có màu, thành thạo theo chủ đề, lịch sử làm bài). Mức thành thạo được lưu vào bảng riêng mỗi lần học sinh nộp bài. Cần thư viện openpyxl (đã thêm vào requirements.txt).

### Ghi nhớ đăng nhập
- Trong hộp thoại đăng nhập có ô **"Ghi nhớ đăng nhập trên thiết bị này"** (mặc định bật). Bật thì lần sau mở app trên cùng điện thoại/máy tính và cùng trình duyệt, app tự đăng nhập, không cần nhập lại PIN hay mã giáo viên.
- Học sinh nhớ 14 ngày, giáo viên nhớ 30 ngày. Quá hạn thì đăng nhập lại một lần.
- Bấm **Đăng xuất** thì xóa ghi nhớ trên máy đó. Đổi PIN (học sinh) hoặc đổi mã giáo viên thì ghi nhớ cũ tự hết hiệu lực.
- Không bật ghi nhớ trên máy dùng chung (máy tính phòng học, tiệm net). Trình duyệt ẩn danh hoặc xóa dữ liệu duyệt web sẽ mất ghi nhớ.
