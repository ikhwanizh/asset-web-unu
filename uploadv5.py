import pandas as pd
import os
import logging
import time
import sys
import json
from tqdm import tqdm
from google.oauth2 import service_account
from google.cloud import storage
from pymongo import MongoClient
from datetime import datetime

# === KONFIGURASI ===
CSV_PATH = "/Users/ikhwaninzaghi/ProjectApp/UNU/inject/partners/data8_cleaned.csv"
LOGO_FOLDER = "/Users/ikhwaninzaghi/ProjectApp/UNU/inject/partners/logo"
FIREBASE_CREDENTIAL_PATH = "/Users/ikhwaninzaghi/ProjectApp/UNU/inject/unu-credential.json"
BUCKET_NAME = "unuy-internal.appspot.com"
MONGO_DB_HOST="unuy-cluster-staging.efqz9kz.mongodb.net"
MONGO_DB_USER="stg-ikhwan"
MONGO_DB_PASSWORD="n4zcXt0EHmReM1c0"
MONGO_DB_NAME="unuy-web"
MONGODB_URI = f"mongodb+srv://{MONGO_DB_USER}:{MONGO_DB_PASSWORD}@{MONGO_DB_HOST}"
COLLECTION_NAME = "partners"

# Gunakan kolom 'Urutan' sebagai sumber order (bukan 'No')
ORDER_COLUMN = "Urutan"

# === INJECTION RULES ===
# Data di-skip jika TIDAK ada logo ATAU TIDAK ada category valid
# Data diinject hanya jika ADA logo DAN ADA category valid
# Semua data yang diinject akan memiliki "status": true

# === CATEGORY MAPPING ===
CATEGORY_MAPPING = {
    # English names
    "Industry & Business Partners": "688b01ff908815f553e78ba5",
    "Educational Partners": "688b020b908815f553e78ba6",
    "Government & Public Sector": "688b0219908815f553e78ba7",
    "International Organizations": "688b0225908815f553e78ba8",
    "Community & Social Partners": "688b022b908815f553e78ba9",
    # Indonesian names
    # "Mitra Industri & Bisnis": "688b01ff908815f553e78ba5",
    # "Mitra Pendidikan": "688b020b908815f553e78ba6",
    # "Pemerintah & Sektor Publik": "688b0219908815f553e78ba7",
    # "Organisasi Internasional": "688b0225908815f553e78ba8",
    # "Mitra Komunitas & Sosial": "688b022b908815f553e78ba9"
}

# === SETUP LOGGING ===
log_filename = f'partner_upload_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log'
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler(log_filename), logging.StreamHandler()]
)

# === INISIALISASI FIREBASE STORAGE ===
try:
    credentials = service_account.Credentials.from_service_account_file(
        FIREBASE_CREDENTIAL_PATH
    )
    storage_client = storage.Client(credentials=credentials)
    bucket = storage_client.bucket(BUCKET_NAME)
    logging.info("✅ Firebase Storage initialized successfully")
    try:
        bucket.reload()
        logging.info(f"✅ Bucket '{BUCKET_NAME}' is accessible")
    except Exception as e:
        if "403" in str(e):
            logging.error(f"❌ Permission denied for bucket '{BUCKET_NAME}'")
            logging.error("   Please check service account permissions")
        elif "404" in str(e):
            logging.error(f"❌ Bucket '{BUCKET_NAME}' not found")
            logging.error("   Please check bucket name is correct")
        else:
            logging.error(f"❌ Cannot access bucket: {str(e)}")
        print("\n💡 To fix this:")
        print("1. Verify bucket name in Firebase Console")
        print("2. Check service account has 'Storage Admin' role")
        print("3. Ensure credentials file is from the correct project")
        exit(1)
except FileNotFoundError:
    logging.error(f"❌ Credential file not found: {FIREBASE_CREDENTIAL_PATH}")
    print("\n💡 Please check:\n1. File path is correct\n2. File exists in the specified location")
    exit(1)
except Exception as e:
    logging.error(f"❌ Failed to initialize Firebase Storage: {str(e)}")
    if "json" in str(e).lower():
        print("\n💡 Invalid credential file format. Ensure it's a valid JSON service account key")
    else:
        print(f"\n💡 Error details: {type(e).__name__}: {str(e)}")
    exit(1)

# === FUNGSI UPLOAD LOGO ===
def upload_logo_to_firebase(logo_filename):
    """
    Upload logo ke Firebase Storage
    Return: Public URL jika berhasil, None jika gagal
    """
    if pd.isna(logo_filename) or logo_filename == "":
        return None
    
    logo_filename = str(logo_filename).strip()
    logo_path = os.path.join(LOGO_FOLDER, logo_filename)
    
    if not os.path.exists(logo_path):
        logging.warning(f"⚠️ File logo tidak ditemukan: {logo_filename}")
        return None
    
    try:
        blob_name = f"partners/logos/{logo_filename}"
        blob = bucket.blob(blob_name)
        file_size = os.path.getsize(logo_path)
        
        max_retries = 3
        for attempt in range(max_retries):
            try:
                blob.upload_from_filename(logo_path)
                break
            except Exception as upload_error:
                if attempt < max_retries - 1:
                    logging.warning(f"⚠️ Upload attempt {attempt + 1} failed, retrying...")
                    time.sleep(2)
                else:
                    raise upload_error
        
        try:
            blob.make_public()
        except Exception as e:
            logging.warning(f"⚠️ Cannot make file public: {logo_filename} - {str(e)}")
        
        public_url = blob.public_url
        logging.info(f"✅ Logo uploaded: {logo_filename} ({file_size/1024:.1f} KB)")
        return public_url
        
    except Exception as e:
        logging.error(f"❌ Failed to upload {logo_filename}: {str(e)}")
        error_msg = str(e).lower()
        if "413" in error_msg or "too large" in error_msg:
            logging.error(f"   File too large. Size: {os.path.getsize(logo_path)/1024/1024:.1f} MB")
        elif "403" in error_msg:
            logging.error("   Permission denied. Check Firebase Storage rules.")
        elif "timeout" in error_msg:
            logging.error("   Upload timeout. Check internet connection.")
        return None

# === FUNGSI GET CATEGORY ID ===
def get_category_id(category_name):
    if pd.isna(category_name) or category_name == "":
        return None
    category_name = str(category_name).strip()
    return CATEGORY_MAPPING.get(category_name)

# === FUNGSI CHECK IF SHOULD SKIP ===
def should_skip_partner(has_logo, has_category, partner_name):
    if not has_logo or not has_category:
        reasons = []
        if not has_logo: reasons.append("no logo")
        if not has_category: reasons.append("no valid category")
        logging.warning(f"⏭️ Skipping '{partner_name}' - {' and '.join(reasons)}")
        return True
    return False

# === FUNGSI CREATE PARTNER DOCUMENT ===
def create_partner_document(row, logo_url, category_id, category_name):
    partner_name = str(row["Nama Partner"]).strip()
    is_main = str(row.get("Partner Utama", "Tidak")).strip().lower() in ["ya", "yes", "true", "1"]
    # Ambil order dari kolom 'Urutan'
    order_val = 0
    if ORDER_COLUMN in row and pd.notna(row[ORDER_COLUMN]):
        try:
            order_val = int(pd.to_numeric(row[ORDER_COLUMN], errors='coerce')) if str(row[ORDER_COLUMN]).strip() != "" else 0
        except (ValueError, TypeError):
            logging.warning(f"⚠️ Invalid '{ORDER_COLUMN}' value for {partner_name}: {row.get(ORDER_COLUMN)}")
            order_val = 0
    
    # Buat document dasar
    doc = {
        "partnerName": partner_name,  # String biasa, bukan multilingual
        "partnerLogo": logo_url if logo_url else "",
        "categoryId": category_id,
        "categoryName": category_name,
        "isMain": is_main,
        "order": order_val,
        "status": True,
        "createdAt": datetime.utcnow(),
        "updatedAt": datetime.utcnow()
    }
    
    # Tambahkan landingOrder hanya untuk 40 order pertama
    if order_val > 0 and order_val <= 40:
        doc["landingOrder"] = order_val
    
    return doc

# === PROSES UTAMA ===
def process_and_upload_partners():
    start_time = time.time()
    # Read CSV
    try:
        df = pd.read_csv(CSV_PATH)
        logging.info(f"✅ CSV file loaded: {len(df)} rows")
    except Exception as e:
        logging.error(f"❌ Failed to read CSV: {str(e)}")
        return

    # Clean data
    df = df.dropna(subset=['Nama Partner'])
    df = df[df['Nama Partner'].str.strip() != '']

    # Normalisasi kolom 'Urutan' ke numeric, lalu sort berdasar 'Urutan'
    if ORDER_COLUMN in df.columns:
        df[ORDER_COLUMN] = pd.to_numeric(df[ORDER_COLUMN], errors='coerce')
        df = df.sort_values(by=ORDER_COLUMN, na_position='last', kind="mergesort")  # stable sort
    else:
        logging.warning(f"⚠️ Kolom '{ORDER_COLUMN}' tidak ditemukan. Order akan default 0 (tidak disortir).")

    print(f"\n📊 Total partners to process: {len(df)}")

    # MongoDB
    try:
        client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
        db = client[MONGO_DB_NAME]
        collection = db[COLLECTION_NAME]
        logging.info("✅ MongoDB connected")
    except Exception as e:
        logging.error(f"❌ MongoDB connection failed: {str(e)}")
        return

    stats = {'success': 0, 'skipped': 0, 'failed': 0, 'no_logo': 0, 'no_category': 0}
    results = []

    print("\n🔄 Starting upload process...\n")

    for idx, row in tqdm(df.iterrows(), total=len(df), desc="Processing Partners"):
        partner_name = str(row["Nama Partner"]).strip()
        try:
            # Logo
            logo_filename = row.get("Nama File Partner", "")
            logo_url = None
            has_logo = False
            if pd.notna(logo_filename) and str(logo_filename).strip() != "":
                logo_url = upload_logo_to_firebase(logo_filename)
                has_logo = (logo_url is not None)
            if not has_logo:
                stats['no_logo'] += 1

            # Category
            category_name = str(row.get("Category_2", "")).strip() if pd.notna(row.get("Category_2")) else ""
            category_id = get_category_id(category_name)
            has_category = (category_id is not None)
            if not has_category:
                stats['no_category'] += 1

            # Skip?
            if should_skip_partner(has_logo, has_category, partner_name):
                stats['skipped'] += 1
                skip_reasons = []
                if not has_logo: skip_reasons.append("no logo")
                if not has_category: skip_reasons.append("no category")
                results.append({
                    "Partner Name": partner_name,
                    "Logo URL": "No logo" if not has_logo else "Logo exists",
                    "Category": category_name or "No category",
                    "Category ID": category_id or "No ID",
                    ORDER_COLUMN: row.get(ORDER_COLUMN, 0),
                    "Is Main": row.get("Partner Utama", ""),
                    "Status": f"Skipped - {' and '.join(skip_reasons)}"
                })
                continue

            # Insert/Upsert
            partner_doc = create_partner_document(row, logo_url, category_id, category_name)
            result = collection.replace_one(
                {"partnerName": partner_doc["partnerName"]},  # partnerName sekarang string langsung
                partner_doc,
                upsert=True
            )
            if result.upserted_id:
                logging.info(f"✅ Added: {partner_name}")
            else:
                logging.info(f"✅ Updated: {partner_name}")

            stats['success'] += 1
            results.append({
                "Partner Name": partner_name,
                "Logo URL": logo_url or "No logo",
                "Category": category_name or "No category",
                "Category ID": category_id or "No ID",
                ORDER_COLUMN: partner_doc["order"],
                "Is Main": partner_doc["isMain"],
                "Status": "Success"
            })

        except Exception as e:
            logging.error(f"❌ Failed '{partner_name}': {str(e)}")
            stats['failed'] += 1
            results.append({
                "Partner Name": partner_name,
                "Logo URL": "Error",
                "Category": row.get("Category_2", ""),
                "Category ID": "Error",
                ORDER_COLUMN: row.get(ORDER_COLUMN, 0),
                "Is Main": row.get("Partner Utama", ""),
                "Status": f"Failed: {str(e)}"
            })

    client.close()
    duration = time.time() - start_time
    print_summary(stats, duration)
    if results:
        export_results(results)

# === UTILITY FUNCTIONS ===
def print_summary(stats, duration):
    print(f"\n{'='*60}")
    print(f"📊 UPLOAD SUMMARY")
    print(f"{'='*60}")
    print(f"✅ Success: {stats['success']} partners (have both logo AND category)")
    print(f"⏭️  Skipped: {stats['skipped']} partners (missing logo OR category)")
    print(f"   - Missing Logo: {stats['no_logo']} partners")
    print(f"   - Missing Valid Category: {stats['no_category']} partners")
    print(f"❌ Failed: {stats['failed']} partners")
    print(f"⏱️  Duration: {duration:.2f} seconds")
    print(f"{'='*60}\n")

def export_results(results):
    result_df = pd.DataFrame(results)
    filename = f"partner_upload_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    result_df.to_csv(filename, index=False)
    print(f"📄 Results exported to: {filename}")

def test_connections():
    print("\n🔍 Testing connections...")
    # Test Mongo
    try:
        client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
        client.server_info()
        print("✅ MongoDB connection: OK")
        client.close()
    except Exception as e:
        print(f"❌ MongoDB connection failed: {str(e)}")
        return False
    # Test Firebase
    try:
        print(f"\n🔍 Testing Firebase Storage bucket: {BUCKET_NAME}")
        if not bucket.exists():
            print(f"❌ Bucket '{BUCKET_NAME}' does not exist or is not accessible")
            print("\n💡 Possible solutions:\n1. Check bucket name\n2. Ensure service account access\n3. Verify bucket in Firebase Console")
            return False
        try:
            _ = list(bucket.list_blobs(max_results=1))
            print("✅ Firebase Storage read permission: OK")
        except Exception as e:
            print(f"❌ Cannot read from bucket: {str(e)}\n💡 The bucket exists but you don't have read permission")
        try:
            test_blob_name = f"_test_connection_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            test_blob = bucket.blob(test_blob_name)
            test_blob.upload_from_string("test", content_type='text/plain')
            print("✅ Firebase Storage write permission: OK")
            try:
                test_blob.make_public()
                print("✅ Firebase Storage public access permission: OK")
            except Exception as e:
                print(f"⚠️ Cannot make files public: {str(e)}\n   Files will be uploaded but may not be publicly accessible")
            test_blob.delete()
        except Exception as e:
            print(f"❌ Cannot write to bucket: {str(e)}\n💡 You have read access but not write access")
            return False
        print(f"\n✅ Firebase Storage connection: OK")
        print(f"   Bucket: {BUCKET_NAME}")
        print(f"   Project: {storage_client.project}")
        try:
            blob_count = 0
            total_size = 0
            for b in bucket.list_blobs(prefix="partners/logos/"):
                blob_count += 1
                total_size += b.size if b.size else 0
                if blob_count >= 100:
                    break
            print(f"\n📊 Current bucket statistics (partners/logos/):")
            print(f"   Files: {blob_count}{'+ (limited check)' if blob_count >= 100 else ''}")
            if total_size > 0:
                print(f"   Total size: {total_size / (1024*1024):.2f} MB")
        except:
            pass
    except Exception as e:
        print(f"❌ Firebase Storage connection failed: {str(e)}")
        error_msg = str(e).lower()
        print("\n💡 Troubleshooting:")
        if "403" in error_msg or "permission" in error_msg:
            print("1. Permission denied - Check roles & bucket name & project match")
        elif "404" in error_msg:
            print("1. Bucket not found - Verify exact bucket name and existence")
        elif "credentials" in error_msg or "auth" in error_msg:
            print("1. Authentication issue - Check credential file & service account")
        elif "ssl" in error_msg or "certificate" in error_msg:
            print("1. SSL/Network issue - Check connection/firewall/proxy")
        else:
            print("1. General error - Check credential path, bucket name, and internet")
        print(f"\n📋 Current configuration:\n   Bucket: {BUCKET_NAME}\n   Credentials: {FIREBASE_CREDENTIAL_PATH}\n   Exists: {os.path.exists(FIREBASE_CREDENTIAL_PATH)}")
        return False
    return True

def preview_data():
    """Preview data dan cek proses/skip, pakai kolom 'Urutan' untuk order."""
    try:
        df = pd.read_csv(CSV_PATH)
        df = df.dropna(subset=['Nama Partner'])
        df = df[df['Nama Partner'].str.strip() != '']

        print(f"\n📋 DATA PREVIEW")
        print(f"{'='*60}")
        print(f"Total partners: {len(df)}")

        # Analisis kolom Urutan
        if ORDER_COLUMN in df.columns:
            df[ORDER_COLUMN] = pd.to_numeric(df[ORDER_COLUMN], errors='coerce')
            print(f"\n📊 Order values (from '{ORDER_COLUMN}' column):")
            print(f"Min: {df[ORDER_COLUMN].min()}, Max: {df[ORDER_COLUMN].max()}")
            print(f"Sample orders: {df[ORDER_COLUMN].head(5).tolist()}")
        else:
            print(f"\n⚠️ Warning: '{ORDER_COLUMN}' column not found - order will default to 0")

        # Category analysis
        if 'Category_2' in df.columns:
            print(f"\n🏷️ Categories (from Category_2):")
            category_counts = df['Category_2'].value_counts()
            print(category_counts)

            print(f"\n📊 Category Mapping Status:")
            for category in category_counts.index:
                if pd.notna(category):
                    category_id = get_category_id(category)
                    status = "✅" if category_id else "❌"
                    print(f"{status} {category} -> {category_id if category_id else 'NO MAPPING'}")

        # Main partners
        if 'Partner Utama' in df.columns:
            print(f"\n⭐ Main Partners:")
            print(df['Partner Utama'].value_counts())

        # Check processed/skipped
        print(f"\n🔍 Checking which partners will be processed/skipped...")
        will_process = 0
        will_skip = []
        missing_logos = []
        missing_categories = []

        for idx, row in df.iterrows():
            partner_name = str(row["Nama Partner"]).strip()
            logo_file = row.get('Nama File Partner', '')
            category_name = str(row.get("Category_2", "")).strip() if pd.notna(row.get("Category_2")) else ""

            # Logo
            has_logo = False
            if pd.notna(logo_file) and str(logo_file).strip() != '':
                logo_path = os.path.join(LOGO_FOLDER, str(logo_file).strip())
                has_logo = os.path.exists(logo_path)
                if not has_logo:
                    missing_logos.append(f"{partner_name}: {str(logo_file).strip()}")

            # Category
            has_category = get_category_id(category_name) is not None
            if not has_category and category_name:
                missing_categories.append(f"{partner_name}: {category_name}")

            # Skip reasons
            skip_reasons = []
            if not has_logo: skip_reasons.append("no logo")
            if not has_category: skip_reasons.append("no category")

            if skip_reasons:
                will_skip.append(f"{partner_name} ({' & '.join(skip_reasons)})")
            else:
                will_process += 1

        print(f"\n✅ Will process: {will_process} partners (have both logo AND category)")
        print(f"⏭️  Will skip: {len(will_skip)} partners (missing logo OR category)")

        if missing_logos:
            print(f"\n⚠️ Missing logo files: {len(missing_logos)}")
            for item in missing_logos[:5]:
                print(f"   - {item}")
            if len(missing_logos) > 5:
                print(f"   ... and {len(missing_logos) - 5} more")

        if missing_categories:
            print(f"\n⚠️ Unknown categories: {len(missing_categories)}")
            for item in missing_categories[:5]:
                print(f"   - {item}")
            if len(missing_categories) > 5:
                print(f"   ... and {len(missing_categories) - 5} more")

        if will_skip:
            print(f"\n⏭️ Partners that will be SKIPPED:")
            for partner in will_skip[:100]:
                print(f"   - {partner}")
            if len(will_skip) > 100:
                print(f"   ... and {len(will_skip) - 100} more")

        # Sample data
        print(f"\n📄 Sample data (first 5 rows):")
        display_cols = [ORDER_COLUMN, 'Nama Partner', 'Category_2', 'Partner Utama']
        available_cols = [col for col in display_cols if col in df.columns]
        if available_cols:
            print(df[available_cols].head())

        print(f"{'='*60}\n")

    except Exception as e:
        print(f"❌ Error reading CSV: {str(e)}")
        import traceback
        traceback.print_exc()

def show_category_mappings():
    print("\n📚 AVAILABLE CATEGORY MAPPINGS")
    print("="*80)
    categories = {}
    for name, cat_id in CATEGORY_MAPPING.items():
        categories.setdefault(cat_id, []).append(name)
    for cat_id, names in categories.items():
        print(f"\n🆔 Category ID: {cat_id}")
        for name in names:
            print(f"   - {name}")
    print("="*80)

def diagnose_firebase_issue():
    print("\n🔍 Diagnosing Firebase Storage issues...")
    print(f"\n1️⃣ Checking credential file...")
    if not os.path.exists(FIREBASE_CREDENTIAL_PATH):
        print(f"❌ Credential file not found: {FIREBASE_CREDENTIAL_PATH}")
        return
    else:
        print(f"✅ Credential file exists")
        try:
            with open(FIREBASE_CREDENTIAL_PATH, 'r') as f:
                cred_data = json.load(f)
                print(f"✅ Valid JSON format")
                print(f"   Project ID: {cred_data.get('project_id', 'Not found')}")
                print(f"   Client Email: {cred_data.get('client_email', 'Not found')}")
        except Exception as e:
            print(f"❌ Invalid JSON format: {str(e)}")
            return
    print(f"\n2️⃣ Initializing storage client...")
    try:
        credentials = service_account.Credentials.from_service_account_file(FIREBASE_CREDENTIAL_PATH)
        storage_client = storage.Client(credentials=credentials)
        print(f"✅ Storage client initialized")
        print(f"   Project: {storage_client.project}")
    except Exception as e:
        print(f"❌ Failed to initialize: {str(e)}")
        return
    print(f"\n3️⃣ Checking bucket '{BUCKET_NAME}'...")
    try:
        bucket = storage_client.bucket(BUCKET_NAME)
        bucket.reload()
        print(f"✅ Bucket accessible")
        print(f"   Location: {bucket.location}")
        print(f"   Storage Class: {bucket.storage_class}")
    except Exception as e:
        print(f"❌ Bucket error: {str(e)}")
        try:
            print(f"\n📋 Available buckets in project:")
            buckets = list(storage_client.list_buckets())
            if buckets:
                for b in buckets[:5]:
                    print(f"   - {b.name}")
                if len(buckets) > 5:
                    print(f"   ... and {len(buckets) - 5} more")
            else:
                print("   No buckets found or no permission to list")
        except:
            print("   Cannot list buckets (insufficient permissions)")
    print("\n💡 Common solutions:")
    print("1. Ensure bucket name matches exactly (case-sensitive)")
    print("2. Grant 'Storage Admin' role to service account")
    print("3. Check if bucket is in the same project as credentials")
    print("4. For Firebase projects, bucket name often ends with '.appspot.com'")

# === MAIN EXECUTION ===
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--diagnose":
        print("🔧 Running in diagnostic mode...")
        diagnose_firebase_issue()
        exit(0)

    print(f"""
    ╔══════════════════════════════════════════╗
    ║   PARTNER DATA UPLOAD WITH ORDER FIELD   ║
    ║          TO FIREBASE & MONGODB           ║
    ╚══════════════════════════════════════════╝

    📌 Injection Rules:
    - ✅ Data AKAN diinject jika: Ada logo DAN ada category
    - ⏭️ Data AKAN diskip jika: Tidak ada logo ATAU tidak ada category
    - All injected data will have "status": true
    - Order field taken from '{ORDER_COLUMN}' column (numeric)
    - Using Category_2 column for category mapping

    📄 Log file: {log_filename}

    💡 Tip: Run 'python {os.path.basename(__file__)} --diagnose' for Firebase diagnostic
    """)

    show_category_mappings()

    if not test_connections():
        print("\n❌ Connection test failed!")
        diagnose = input("\n🔧 Run Firebase diagnostic tool? (y/n): ")
        if diagnose.lower() == 'y':
            diagnose_firebase_issue()
        print("\n❌ Please fix connection issues before proceeding.")
        exit(1)

    preview_data()

    confirm = input("\n🤔 Continue with upload? (y/n): ")
    if confirm.lower() == 'y':
        process_and_upload_partners()
    else:
        print("❌ Process cancelled.")
