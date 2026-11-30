"""Persian source strings with English and Arabic interface translations."""
import re
from pathlib import Path

# Each source line can contain numbered fields for values supplied by the store.
_ROWS = """
خرید اکانت|Buy an account|شراء حساب
حساب کاربری / زیرمجموعه‌گیری|Account / referrals|الحساب والإحالات
مشاوره تخصصی|Consultation|الاستشارة
پشتیبانی / تیکت|Support / ticket|الدعم والتذاكر
پنل مدیریت|Admin panel|لوحة الإدارة
زبان|Language|اللغة
زبان تغییر کرد.|Language updated.|تم تغيير اللغة.
سلام 👋 به فروشگاه ما خوش آمدید!|Hello 👋 Welcome to our store!|مرحباً 👋 أهلاً بك في متجرنا!
از منوی زیر یکی از گزینه‌ها را انتخاب کنید:|Choose an option below:|اختر أحد الخيارات أدناه:
این لینک دعوت برای کاربران جدید است؛ حساب شما از قبل وجود دارد.|This invitation is for new users. You already have an account.|رابط الدعوة مخصص للمستخدمين الجدد. لديك حساب بالفعل.
عضویت شما تایید شد. با تشکر!|Membership confirmed. Thank you!|تم تأكيد عضويتك. شكراً لك!
عضویت تایید شد! از منوی زیر یکی از گزینه‌ها را انتخاب کنید:|Membership confirmed! Choose an option below:|تم تأكيد عضويتك! اختر أحد الخيارات أدناه:
انصراف|Cancel|إلغاء
لغو|Cancel|إلغاء
بازگشت|Back|رجوع
عملیات لغو شد.|Action canceled.|تم إلغاء العملية.
منوی اصلی:|Main menu:|القائمة الرئيسية:
حساب شما یافت نشد. لطفاً /start بزنید.|Account not found. Send /start.|لم نجد حسابك. أرسل /start.
حساب شما یافت نشد.|Account not found.|لم نجد حسابك.
شناسه کاربری:|User ID:|معرّف المستخدم:
موجودی کیف پول:|Wallet balance:|رصيد المحفظة:
تعداد خریدهای موفق:|Completed purchases:|عدد المشتريات المكتملة:
لینک دعوت اختصاصی شما:|Your invitation link:|رابط دعوتك:
یکی از گزینه‌های زیر را انتخاب کنید:|Choose an option below:|اختر أحد الخيارات أدناه:
جهت دریافت مشاوره تخصصی با پشتیبانی ما در ارتباط باشید.|Contact support to arrange a consultation.|تواصل مع الدعم لترتيب استشارة.
افزایش اعتبار|Add funds|شحن الرصيد
برای افزایش موجودی، اطلاع‌رسانی خواهد شد. لطفاً با پشتیبانی در تماس باشید.|Contact support for details about adding funds.|تواصل مع الدعم للاستفسار عن شحن الرصيد.
درخواست برداشت|Request withdrawal|طلب سحب
آمار زیرمجموعه‌ها|Referral statistics|إحصاءات الإحالات
بازگشت به منوی اصلی|Main menu|القائمة الرئيسية
آمار و جزئیات زیرمجموعه‌ها|Referral statistics|إحصاءات الإحالات
زیرمجموعه سطح اول (۱۵٪ پورسانت):|Direct referrals (15% commission):|الإحالات المباشرة (عمولة ١٥٪):
زیرمجموعه سطح دوم (۵٪ پورسانت):|Second-level referrals (5% commission):|إحالات المستوى الثاني (عمولة ٥٪):
مجموع کل زیرمجموعه‌ها:|Total referrals:|إجمالي الإحالات:
موجودی فعلی کیف پول:|Current wallet balance:|رصيد المحفظة الحالي:
(پورسانت خریدهای زیرمجموعه‌ها به صورت خودکار به کیف پول شما واریز می‌شود)|(Commissions on referral purchases are credited to your wallet automatically.)|(تُضاف عمولات مشتريات المحالين تلقائياً إلى محفظتك.)
{0} نفر|{0} people|{0} أشخاص
{0} تومان|{0} toman|{0} تومان
موجودی شما کمتر از حداقل برداشت ({0} تومان) است.|Your balance is below the withdrawal minimum of {0} toman.|رصيدك أقل من الحد الأدنى للسحب وهو {0} تومان.
درخواست برداشت درآمد|Withdraw earnings|سحب الأرباح
موجودی فعلی شما:|Available balance:|رصيدك الحالي:
لطفاً مبلغ موردنظر برای برداشت را به <b>تومان</b> وارد کنید (حداقل <b>{0} تومان</b>):|Enter the withdrawal amount in <b>toman</b> (minimum <b>{0} toman</b>):|أدخل مبلغ السحب <b>بالتومان</b> (الحد الأدنى <b>{0} تومان</b>):
مقدار واردشده معتبر نیست. لطفاً یک عدد به تومان وارد کنید:|Enter a valid amount in toman:|أدخل مبلغاً صالحاً بالتومان:
مبلغ برداشت باید حداقل {0} تومان باشد.|The minimum withdrawal is {0} toman.|الحد الأدنى للسحب {0} تومان.
موجودی کیف پول شما برای این مبلغ کافی نیست.|Insufficient wallet balance.|رصيد محفظتك غير كافٍ.
روش دریافت مبلغ را انتخاب کنید:|Choose a payout method:|اختر طريقة استلام المبلغ:
TRC20 (ترون)|TRC20 (TRON)|TRC20 (ترون)
شماره شبا|Iranian IBAN|رقم الآيبان الإيراني
لطفاً آدرس TRC20 (شبکه ترون) خود را وارد کنید:|Enter your TRC20 address on the TRON network:|أدخل عنوان TRC20 الخاص بك على شبكة ترون:
لطفاً شماره شبا (IR…) خود را وارد کنید:|Enter your Iranian IBAN (IR…):|أدخل رقم الآيبان الإيراني (IR…):
آدرس TRC20 واردشده معتبر نیست. دوباره تلاش کنید:|Invalid TRC20 address. Try again:|عنوان TRC20 غير صالح. حاول مجدداً:
تأیید درخواست برداشت:|Confirm withdrawal:|تأكيد طلب السحب:
مبلغ:|Amount:|المبلغ:
روش: TRC20|Method: TRC20|الطريقة: TRC20
روش: شبا|Method: Iranian IBAN|الطريقة: الآيبان الإيراني
آدرس:|Address:|العنوان:
شماره شبا:|IBAN:|الآيبان:
آیا مطمئن هستید؟|Confirm this request?|هل تؤكد الطلب؟
تأیید درخواست|Confirm request|تأكيد الطلب
شماره شبا معتبر نیست (باید با IR شروع شده و ۲۴ کاراکتر باشد):|Invalid IBAN. Enter 24 characters starting with IR:|رقم الآيبان غير صالح. أدخل ٢٤ حرفاً بدءاً بـ IR:
درخواست لغو شد.|Request canceled.|أُلغي الطلب.
درخواست برداشت لغو شد.|Withdrawal canceled.|أُلغي طلب السحب.
مبلغ نامعتبر است.|Invalid amount.|المبلغ غير صالح.
کاربر یافت نشد.|User not found.|لم نجد المستخدم.
موجودی کیف پول شما کافی نیست.|Insufficient wallet balance.|رصيد المحفظة غير كافٍ.
خطای سیستمی در ثبت درخواست.|Unable to save your request.|تعذر تسجيل طلبك.
درخواست ثبت شد.|Request saved.|تم تسجيل الطلب.
درخواست برداشت شما با موفقیت ثبت شد!|Withdrawal request submitted!|تم إرسال طلب السحب!
کد پیگیری درخواست:|Tracking ID:|رقم المتابعة:
روش تسویه:|Payout method:|طريقة الدفع:
مقصد:|Destination:|الوجهة:
مبلغ از کیف پول شما کسر گردید و پس از بررسی ادمین، واریز انجام خواهد شد.|We have deducted the amount from your wallet. Your payout will follow admin review.|خُصم المبلغ من محفظتك وسيُحوّل بعد مراجعة الإدارة.
دسترسی محدود است|Membership required|العضوية مطلوبة
برای استفاده از خدمات ربات، ابتدا باید در کانال رسمی ما عضو شوید.|Join our official channel to use this bot.|انضم إلى قناتنا الرسمية لاستخدام البوت.
پس از عضویت، روی دکمه <b>«تایید عضویت»</b> کلیک کنید.|Then tap <b>Confirm membership</b>.|ثم اضغط <b>تأكيد العضوية</b>.
عضویت در کانال|Join channel|الانضمام إلى القناة
تایید عضویت|Confirm membership|تأكيد العضوية
لطفاً ابتدا در کانال عضو شوید.|Join the channel first.|انضم إلى القناة أولاً.
"""
_ROWS += """
در حال حاضر هیچ محصولی برای خرید فعال نیست.|There are no products available right now.|لا توجد منتجات متاحة حالياً.
لیست محصولات و سرویس‌های فعال:|Available products and services:|المنتجات والخدمات المتاحة:
لطفاً محصول مورد نظر خود را برای خرید انتخاب کنید:|Choose a product to purchase:|اختر المنتج الذي ترغب بشرائه:
شناسه محصول نامعتبر است|Invalid product ID.|معرّف المنتج غير صالح.
محصول پیدا نشد یا غیرفعال است|This product is unavailable.|هذا المنتج غير متاح.
توضیحات:|Description:|الوصف:
توضیحاتی ثبت نشده است.|No description available.|لا يوجد وصف.
قیمت:|Price:|السعر:
لطفاً روش پرداخت یا اعمال کد تخفیف را انتخاب کنید:|Choose a payment method or apply a discount code:|اختر طريقة الدفع أو أدخل رمز خصم:
پرداخت آنلاین (درگاه زیبال)|Pay online (Zibal)|الدفع الإلكتروني (زيبال)
پرداخت با تتر — USDT (TRC20)|Pay with USDT (TRC20)|الدفع بالتيثر USDT (TRC20)
پرداخت از کیف پول|Pay from wallet|الدفع من المحفظة
اعمال کد تخفیف|Apply discount code|تطبيق رمز الخصم
خطا در پردازش درخواست|Unable to process the request.|تعذرت معالجة الطلب.
این فاکتور منقضی شده است. لطفاً دوباره تلاش کنید.|Invoice expired. Please try again.|انتهت صلاحية الفاتورة. حاول مجدداً.
محصول یافت نشد یا غیرفعال است|This product is unavailable.|هذا المنتج غير متاح.
ظرفیت کد تخفیف در این لحظه تکمیل شده است.|The discount code has reached its usage limit.|بلغ رمز الخصم الحد الأقصى للاستخدام.
لطفاً بدون کد تخفیف ادامه دهید یا کد دیگری وارد کنید.|Continue without a discount or enter another code.|تابع دون خصم أو أدخل رمزاً آخر.
لطفاً بدون کد تخفیف ادامه دهید.|Continue without a discount code.|تابع دون رمز خصم.
خطای سیستمی در ایجاد فاکتور. به پشتیبانی اطلاع دهید.|Could not create the invoice. Contact support.|تعذر إنشاء الفاتورة. تواصل مع الدعم.
خطا در اتصال به درگاه پرداخت: {0}|Could not connect to the payment gateway: {0}|تعذر الاتصال ببوابة الدفع: {0}
پرداخت آنلاین (زیبال)|Online payment (Zibal)|الدفع الإلكتروني (زيبال)
محصول:|Product:|المنتج:
مبلغ قابل پرداخت:|Amount due:|المبلغ المستحق:
برای انتقال به درگاه پرداخت روی دکمه زیر کلیک کنید:|Tap below to open the payment gateway:|اضغط أدناه لفتح بوابة الدفع:
پرداخت از طریق زیبال|Pay via Zibal|الدفع عبر زيبال
انصراف از پرداخت|Cancel payment|إلغاء الدفع
پرداخت با تتر (TRC-20)|Pay with USDT (TRC-20)|الدفع بالتيثر (TRC-20)
آدرس کیف پول (TRC-20):|Wallet address (TRC-20):|عنوان المحفظة (TRC-20):
فقط شبکه <b>TRON (TRC-20)</b> را انتخاب کنید.|Use only the <b>TRON (TRC-20)</b> network.|اختر شبكة <b>TRON (TRC-20)</b> فقط.
پس از ارسال، <b>هش تراکنش (TxID)</b> را اینجا ارسال کنید.|After transferring, send the <b>transaction hash (TxID)</b> here.|بعد التحويل، أرسل <b>معرّف المعاملة (TxID)</b> هنا.
پرداخت کردم / ارسال TxID|I paid / send TxID|دفعت / إرسال TxID
حساب کاربری شما یافت نشد. لطفاً دوباره /start بزنید.|Account not found. Send /start again.|لم نجد حسابك. أرسل /start مجدداً.
موجودی کیف پول ناکافی|Insufficient wallet balance|رصيد المحفظة غير كافٍ
موجودی فعلی:|Current balance:|الرصيد الحالي:
مبلغ مورد نیاز:|Amount needed:|المبلغ المطلوب:
کسری:|Shortfall:|المبلغ المتبقي:
لطفاً روش پرداخت دیگری انتخاب کنید:|Choose another payment method:|اختر طريقة دفع أخرى:
ظرفیت کد تخفیف تکمیل شده است.|Discount usage limit reached.|بلغ رمز الخصم الحد الأقصى للاستخدام.
خطای سیستمی در پردازش پرداخت. به پشتیبانی اطلاع دهید.|Payment processing failed. Contact support.|تعذرت معالجة الدفع. تواصل مع الدعم.
پرداخت از کیف پول با موفقیت انجام شد!|Wallet payment successful!|تم الدفع من المحفظة!
مبلغ پرداختی:|Amount paid:|المبلغ المدفوع:
شماره فاکتور:|Invoice number:|رقم الفاتورة:
موجودی جدید کیف پول شما: {0} تومان|New wallet balance: {0} toman|رصيد محفظتك الجديد: {0} تومان
سفارش شما ثبت شد و لایسنس/محصول به زودی برای شما ارسال می‌گردد.|Order received. Your license or product will be sent soon.|تم تسجيل طلبك. سيُرسل الترخيص أو المنتج قريباً.
پرداخت موفق|Payment successful|تم الدفع بنجاح
لطفاً هش تراکنش را ارسال کنید.|Send the transaction hash.|أرسل معرّف المعاملة.
هش تراکنش معتبر به نظر نمی‌رسد.|The transaction hash appears invalid.|يبدو أن معرّف المعاملة غير صالح.
لطفاً TxID را از کیف پول خود کپی و ارسال کنید.|Copy the TxID from your wallet and send it here.|انسخ TxID من محفظتك وأرسله هنا.
نشست پرداخت منقضی شده است.|Payment session expired.|انتهت جلسة الدفع.
فاکتور یافت نشد یا قبلاً پردازش شده است.|Invoice missing or already processed.|الفاتورة غير موجودة أو تمت معالجتها.
هش تراکنش دریافت شد.|Transaction hash received.|تم استلام معرّف المعاملة.
تراکنش شما در صف بررسی قرار گرفت. پس از تأیید اتوماتیک یا دستی، سفارش فعال می‌شود.|Your transaction is awaiting verification. Your order will activate once confirmed.|معاملتك قيد المراجعة. سيُفعّل طلبك بعد التأكيد.
داده نامعتبر|Invalid data|البيانات غير صالحة
لطفاً <b>هش تراکنش (TxID)</b> را از کیف پول خود کپی و ارسال کنید:|Copy the <b>transaction hash (TxID)</b> from your wallet and send it here:|انسخ <b>معرّف المعاملة (TxID)</b> من محفظتك وأرسله هنا:
شناسه فاکتور نامعتبر است|Invalid invoice ID|معرّف الفاتورة غير صالح
فرآیند پرداخت لغو شد.|Payment canceled.|تم إلغاء الدفع.
هر زمان آماده بودید می‌توانید مجدداً اقدام به خرید کنید.|You can start a new purchase whenever you are ready.|يمكنك بدء عملية شراء جديدة متى شئت.
لغو شد|Canceled|أُلغي
لغو شد.|Canceled.|أُلغي.
انصراف و بازگشت به خرید|Cancel and return to shopping|إلغاء والعودة إلى التسوق
لطفاً کد تخفیف خود را به صورت متنی ارسال کنید:|Send your discount code as text:|أرسل رمز الخصم كنص:
لطفاً یک کد تخفیف معتبر وارد کنید.|Enter a valid discount code.|أدخل رمز خصم صالحاً.
نشست تخفیف منقضی شده است. لطفاً فرآیند خرید را مجدداً آغاز کنید.|Discount session expired. Start your purchase again.|انتهت جلسة الخصم. ابدأ الشراء من جديد.
محصول مورد نظر یافت نشد یا غیرفعال است.|This product is unavailable.|هذا المنتج غير متاح.
کد تخفیف وارد شده نامعتبر است یا وجود ندارد.|Unknown or invalid discount code.|رمز الخصم غير صالح أو غير موجود.
مهلت استفاده از این کد تخفیف به پایان رسیده است.|This discount code has expired.|انتهت صلاحية رمز الخصم.
ظرفیت استفاده از این کد تخفیف تکمیل شده است.|This discount code has reached its usage limit.|بلغ رمز الخصم الحد الأقصى للاستخدام.
کد تخفیف با موفقیت اعمال شد!|Discount applied!|تم تطبيق الخصم!
قیمت اصلی:|Original price:|السعر الأصلي:
قیمت با تخفیف:|Discounted price:|السعر بعد الخصم:
لطفاً روش پرداخت را انتخاب کنید:|Choose a payment method:|اختر طريقة الدفع:
لطفاً کد تخفیف را به صورت متن ارسال کنید.|Send your discount code as text.|أرسل رمز الخصم كنص.
بازگشت به دسته‌بندی‌ها|Back to categories|العودة إلى الفئات
خرید این محصول|Buy this product|شراء هذا المنتج
بازگشت به محصولات|Back to products|العودة إلى المنتجات
فرآیند لغو شد.|Canceled.|تم الإلغاء.
ثبت تیکت پشتیبانی جدید|New support ticket|تذكرة دعم جديدة
لطفاً <b>موضوع تیکت</b> خود را ارسال کنید (بین ۳ تا ۱۰۰ کاراکتر):|Send a <b>subject</b> for your ticket (3–100 characters):|أرسل <b>موضوع التذكرة</b> (٣–١٠٠ حرف):
موضوع تیکت باید بین ۳ تا ۱۰۰ کاراکتر باشد. لطفاً دوباره ارسال کنید:|Enter a subject between 3 and 100 characters:|أدخل موضوعاً من ٣ إلى ١٠٠ حرف:
موضوع:|Subject:|الموضوع:
حالا لطفاً <b>متن کامل پیام یا مشکل خود</b> را ارسال کنید (متن، عکس، فایل یا مستند):|Describe your <b>question or issue</b>. You can send text, a photo or a file:|أرسل <b>تفاصيل رسالتك أو مشكلتك</b> كنص أو صورة أو ملف:
تیکت شما با شناسه <code>#{0}</code> ثبت و به تیم پشتیبانی ارسال شد.|Ticket <code>#{0}</code> was sent to support.|أُرسلت التذكرة <code>#{0}</code> إلى فريق الدعم.
به زودی پاسخ را از همینجا دریافت خواهید کرد.|You will receive the reply here.|ستتلقى الرد هنا.
درخواست مشاوره رایگان|Request a free consultation|طلب استشارة مجانية
برای هماهنگی مشاوره، ۴ مرحله کوتاه را پر کنید.|Complete four steps to arrange your consultation.|أكمل أربع خطوات لترتيب استشارتك.
مرحله ۱ از ۴ — <b>نام و نام خانوادگی</b> خود را ارسال کنید:|Step 1 of 4 — Send your <b>full name</b>:|الخطوة ١ من ٤ — أرسل <b>اسمك الكامل</b>:
نام باید بین ۳ تا ۲۵۶ کاراکتر باشد. لطفاً دوباره ارسال کنید:|Enter a name between 3 and 256 characters:|أدخل اسماً من ٣ إلى ٢٥٦ حرفاً:
مرحله ۲ از ۴ — <b>شماره تماس</b> خود را ارسال کنید|Step 2 of 4 — Send your <b>phone number</b>|الخطوة ٢ من ٤ — أرسل <b>رقم هاتفك</b>
(مثلاً 09121234567) یا از دکمه «اشتراک گذاری شماره تماس» استفاده کنید:|(for example 09121234567), or tap Share contact:|(مثلاً 09121234567)، أو اضغط مشاركة رقم الهاتف:
شماره دریافت نشد. دوباره تلاش کنید.|No phone number received. Try again.|لم نستلم الرقم. حاول مجدداً.
قالب شماره نامعتبر است. لطفاً دوباره ارسال کنید:|Invalid number format. Try again:|صيغة الرقم غير صالحة. حاول مجدداً:
مرحله ۳ از ۴ — <b>موضوع مشاوره / نیاز</b> خود را بنویسید|Step 3 of 4 — Describe your <b>consultation topic</b>|الخطوة ٣ من ٤ — اكتب <b>موضوع الاستشارة</b>
مرحله ۳ از ۴ — <b>موضوع مشاوره / نیاز</b> خود را بنویسید:|Step 3 of 4 — Describe your <b>consultation topic</b>:|الخطوة ٣ من ٤ — اكتب <b>موضوع الاستشارة</b>:
(مثلاً: مشاوره برای مسیر یادگیری، بازاریابی سایت فروشگاهی، تحلیل داده):|(for example a learning plan, online marketing, or data analysis):|(مثلاً خطة تعلم أو تسويق متجر إلكتروني أو تحليل بيانات):
لطفاً شماره را بهصورت متنی یا با دکمه اشتراکگذاری ارسال کنید:|Type your number or use Share contact:|اكتب رقمك أو استخدم زر مشاركة رقم الهاتف:
شماره معتبر نیست. لطفاً شماره ایرانی (مثل 09121234567) را ارسال کنید:|Enter a valid Iranian number, such as 09121234567:|أدخل رقماً إيرانياً صالحاً مثل 09121234567:
موضوع باید بین ۳ تا ۲۵۶ کاراکتر باشد. لطفاً دوباره ارسال کنید:|Enter a topic between 3 and 256 characters:|أدخل موضوعاً من ٣ إلى ٢٥٦ حرفاً:
مرحله ۴ از ۴ — <b>زمان مناسب</b> برای تماس را بگویید (اختیاری)|Step 4 of 4 — Enter a <b>preferred contact time</b> (optional)|الخطوة ٤ من ٤ — حدّد <b>الوقت المناسب للاتصال</b> (اختياري)
یا «رد شدن» را بزنید:|Or tap Skip:|أو اضغط تخطّي:
بررسی اطلاعات|Review details|مراجعة البيانات
نام کامل:|Full name:|الاسم الكامل:
شماره تماس:|Phone number:|رقم الهاتف:
موضوع / نیاز:|Consultation topic:|موضوع الاستشارة:
زمان پیشنهادی:|Preferred time:|الوقت المقترح:
آیا اطلاعات صحیح است؟|Are these details correct?|هل هذه البيانات صحيحة؟
درخواست شما ثبت شد.|Your request was submitted.|تم تسجيل طلبك.
کد پیگیری:|Tracking ID:|رقم المتابعة:
بهزودی کارشناسان ما با شما تماس خواهند گرفت.|Our team will contact you soon.|سيتواصل فريقنا معك قريباً.
"""
_ROWS += """
رد شدن|Skip|تخطّي
تأیید و ثبت|Confirm and submit|تأكيد وإرسال
ویرایش|Edit|تعديل
مرحله ۱ از ۴ — نام و نام خانوادگی را دوباره ارسال کنید:|Step 1 of 4 — Send your full name again:|الخطوة ١ من ٤ — أرسل اسمك الكامل مجدداً:
لطفاً ابتدا /start را ارسال کنید.|Send /start first.|أرسل /start أولاً.
تا ۴۵ دقیقه دقیقاً همین مبلغ را ارسال کنید؛ چهار رقم اعشار برای شناسایی فاکتور ضروری است.|Send the exact amount within 45 minutes. Include all four decimal places so we can match your invoice.|أرسل المبلغ المحدد خلال ٤٥ دقيقة مع الأرقام العشرية الأربعة حتى نتمكن من مطابقة الفاتورة.
پرداخت به‌صورت خودکار بررسی می‌شود.|Your payment will be checked automatically.|سيتم التحقق من دفعتك تلقائياً.
"""
_ROWS += """
پرداخت فاکتور {0} تأیید شد.|Payment confirmed for invoice {0}.|تم تأكيد دفع الفاتورة {0}.
سفارش شما در انتظار تحویل توسط پشتیبانی است.|Support will deliver your order.|سيتولى فريق الدعم تسليم طلبك.
هشدار انقضای اشتراک|Subscription expiry reminder|تذكير بانتهاء الاشتراك
تمدید اشتراک|Renew subscription|تجديد الاشتراك
اشتراک شما برای محصول با شناسه|Your subscription for product|اشتراكك في المنتج
تا|expires in|ينتهي خلال
{0} روز دیگر|{0} days|{0} أيام
منقضی می‌شود.|.| .
برای جلوگیری از قطع دسترسی، همین حالا تمدید کنید.|Renew now to keep access.|جدّد الآن للحفاظ على وصولك.
پاسخ پشتیبانی به تیکت #{0}|Support reply to ticket #{0}|رد الدعم على التذكرة #{0}
پاسخ:|Reply:|الرد:
دسترسی شما به ربات مسدود شده است.|Your access to this bot is blocked.|تم حظر وصولك إلى البوت.
"""
_ROWS += "\n" + Path(__file__).with_name("admin_translations.txt").read_text(encoding="utf-8-sig")
_strings = {}
_templates = []
for row in _ROWS.strip().splitlines():
    if not row:
        continue
    source, english, arabic = row.split("|")
    translations = {"en": english, "ar": arabic}
    if "{0}" in source:
        # Prices and counts must be numeric. Identifiers in other templates can be text.
        slot = r"([\d,.]+)" if source in ("{0} تومان", "{0} نفر") else r"(.+?)"
        _templates.append((re.compile(re.escape(source).replace(re.escape("{0}"), slot)), translations))
    else:
        _strings[source] = translations

_emoji = re.compile(r"^([^\w\s<>()«»]+\s+)(.+)$")
_markup = re.compile(r"(<code>.*?</code>|<[^>]*>)")
_product_price = re.compile(r"(.+ — )([\d,.]+) تومان")


def _segment(text, language):
    if text in _strings:
        return _strings[text][language]
    for pattern, translations in _templates:
        match = pattern.fullmatch(text)
        if match:
            return translations[language].format(*match.groups())
    price = _product_price.fullmatch(text)
    if price:
        return price[1] + _segment(price[2] + " تومان", language)
    return text


def _line(text, language):
    if not text:
        return text
    prefix = ""
    match = _emoji.match(text)
    if match:
        prefix, text = match.groups()
    translated = _segment(text, language)
    if translated != text:
        return prefix + translated
    parts = _markup.split(text)
    for index in range(0, len(parts), 2):
        part = parts[index]
        content = part.strip()
        if content:
            parts[index] = part.replace(content, _segment(content, language), 1)
    return prefix + "".join(parts)


def translate(text, language):
    if language not in ("en", "ar"):
        return text
    return "\n".join(_line(line, language) for line in text.split("\n"))


MENU_LABELS = {
    translate(label, language): label
    for label in (
        "🛍 خرید اکانت", "👤 حساب کاربری / زیرمجموعه‌گیری", "📝 مشاوره تخصصی",
        "🎫 پشتیبانی / تیکت", "⚙️ پنل مدیریت", "🌐 زبان", "❌ انصراف",
    )
    for language in ("fa", "en", "ar")
}
